#!/usr/bin/env python3
"""Сравнение диагностик batch-режима (сервис) и LSP (тёплый движок) на одном модуле.

Запуск на VM: python3 lsp_compare.py
Печатает коды диагностик из обоих источников и разницу.
"""

import json
import os
import queue
import subprocess
import threading
import time
import urllib.request

IMAGE = "bsl-language-server:latest"
CONFIG_DIR = "/home/kali/bsl-docker/config"
PLATFORM_DIR = "/home/kali/bsl-platform/bin"
TOKEN_FILE = "/home/kali/bsl-api/.token"
SERVICE = "http://localhost:8080/check"

MODULE = """Процедура ТестСравнения()
    Массив = Новый Массив;
    Массив.НесуществующийМетод();
    Результат = СтрНайти();
    Если Истина Тогда
        Сообщить("x");
    КонецЕсли;
КонецПроцедуры
"""


def batch_codes():
    token = open(TOKEN_FILE).read().strip()
    body = json.dumps({"filename": "Сравнение.bsl", "text": MODULE, "user": "compare"}).encode()
    req = urllib.request.Request(
        SERVICE, data=body, method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        data = json.load(r)
    codes = {d["code"] for d in data["errors"] + data["warnings"]}
    return codes, data["duration_ms"], data["summary"]


class Lsp:
    def __init__(self, proc):
        self.proc = proc
        self.next_id = 1
        self.inbox = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()

    def _read_one(self):
        headers = b""
        while not headers.endswith(b"\r\n\r\n"):
            ch = self.proc.stdout.read(1)
            if not ch:
                return None
            headers += ch
        length = int([h for h in headers.decode().split("\r\n")
                      if h.lower().startswith("content-length")][0].split(":", 1)[1])
        return json.loads(self.proc.stdout.read(length).decode())

    def _reader(self):
        while True:
            m = self._read_one()
            self.inbox.put(m)
            if m is None:
                return

    def send(self, msg):
        body = json.dumps(msg, ensure_ascii=False).encode()
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def request(self, method, params):
        rid = self.next_id
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return rid

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def wait(self, pred, timeout):
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            try:
                m = self.inbox.get(timeout=left)
            except queue.Empty:
                return None
            if m is None:
                return None
            if pred(m):
                return m


def lsp_codes():
    cmd = ["docker", "run", "--rm", "-i",
           "-v", f"{CONFIG_DIR}:/config:ro",
           "-v", f"{PLATFORM_DIR}:/opt/1c/bin:ro",
           IMAGE, "lsp", "-c", "/config/.bsl-language-server.json"]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    lsp = Lsp(proc)
    t0 = time.monotonic()
    rid = lsp.request("initialize", {"processId": None, "rootUri": "file:///work",
                                     "capabilities": {}})
    lsp.wait(lambda m: m.get("id") == rid, 180)
    lsp.notify("initialized", {})
    init_s = time.monotonic() - t0

    uri = "file:///work/compare.bsl"
    t = time.monotonic()
    lsp.notify("textDocument/didOpen", {"textDocument": {
        "uri": uri, "languageId": "bsl", "version": 1, "text": MODULE}})
    lsp.notify("textDocument/didSave", {"textDocument": {"uri": uri}, "text": MODULE})
    diags = {}
    first = lsp.wait(lambda m: m.get("method") == "textDocument/publishDiagnostics"
                     and m["params"]["uri"] == uri, 120)
    if first:
        diags = {d.get("code") for d in first["params"]["diagnostics"]}
    # дочитываем возможные дополнительные публикации
    while True:
        m = lsp.wait(lambda m: m.get("method") == "textDocument/publishDiagnostics"
                     and m["params"]["uri"] == uri, 5)
        if not m:
            break
        diags |= {d.get("code") for d in m["params"]["diagnostics"]}
    took = time.monotonic() - t
    codes = {c for c in diags if c}
    proc.stdin.close()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
    return codes, init_s, took


def main():
    b_codes, b_ms, b_summary = batch_codes()
    print(f"batch: {sorted(b_codes)} | ms={b_ms} | {b_summary}")
    l_codes, init_s, took = lsp_codes()
    print(f"lsp:   {sorted(l_codes)} | init={init_s:.2f}s | first+quiet={took:.2f}s")
    print(f"only batch: {sorted(b_codes - l_codes)}")
    print(f"only lsp:   {sorted(l_codes - b_codes)}")
    print("match:", b_codes == l_codes)


if __name__ == "__main__":
    main()
