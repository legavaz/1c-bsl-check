"""Тёплый движок BSL Language Server: один долгоживущий процесс в режиме LSP.

Экономит ~18 секунд на проверку: JVM и разбор hbk выполняются один раз при старте,
дальше диагностика запрашивается через textDocument/diagnostic (pull-модель).

Важно: диагностики и v8platform применяются из ЛОКАЛЬНОЙ конфигурации рабочей области
(`.bsl-language-server.json` в корне workspace), а не из `-c`. Поэтому файл конфигурации
кладётся в рабочий каталог, который монтируется как /work.
"""

import json
import os
import queue
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

JAR = "/opt/bsl/bsl-language-server.jar"
USER_MAX = 150

SEVERITY = {1: "Error", 2: "Warning", 3: "Information", 4: "Hint"}


class EngineError(RuntimeError):
    pass


class LspEngine:
    def __init__(self, work_dir: Path, config_path: str, java_opts: list[str],
                 startup_timeout: int = 180, request_timeout: int = 120):
        self.work_dir = work_dir
        self.config_path = config_path
        self.java_opts = java_opts
        self.startup_timeout = startup_timeout
        self.request_timeout = request_timeout
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.next_id = 1
        self.generation = 0
        # читаем stdout в отдельном потоке: select() на buffered-потоке пропускает
        # данные, уже попавшие в буфер, и запрос ложно уходит в таймаут
        self.inbox: queue.Queue = queue.Queue()
        self.reader: threading.Thread | None = None

    # ---------- низкий уровень ----------
    def _start(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        # локальная конфигурация рабочей области: без неё диагностики не применяются
        if os.path.exists(self.config_path):
            shutil.copyfile(self.config_path, self.work_dir / ".bsl-language-server.json")

        cmd = ["java", *self.java_opts, "-jar", JAR, "lsp", "-c", self.config_path]
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=str(self.work_dir),
        )
        self.next_id = 1
        rid = self._send_request("initialize", {
            "processId": None,
            "rootUri": self.work_dir.as_uri(),
            "workspaceFolders": [{"uri": self.work_dir.as_uri(), "name": "work"}],
            "capabilities": {"textDocument": {"diagnostic": {}}},
        })
        self._start_reader()
        self._wait_response(rid, self.startup_timeout)
        self._send_notify("initialized", {})
        self.generation += 1

    def _ensure(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            self._start()

    def _restart(self) -> None:
        self._stop()
        self._start()

    def _stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def _send(self, message: dict) -> None:
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def _send_request(self, method: str, params) -> int:
        rid = self.next_id
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return rid

    def _send_notify(self, method: str, params) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _start_reader(self) -> None:
        self.inbox = queue.Queue()
        stream = self.proc.stdout

        def loop() -> None:
            try:
                while True:
                    headers = b""
                    while not headers.endswith(b"\r\n\r\n"):
                        ch = stream.read(1)
                        if not ch:
                            self.inbox.put(None)
                            return
                        headers += ch
                    length = int(
                        [h for h in headers.decode().split("\r\n")
                         if h.lower().startswith("content-length")][0].split(":", 1)[1]
                    )
                    body = b""
                    remaining = length
                    while remaining > 0:
                        chunk = stream.read(remaining)
                        if not chunk:
                            self.inbox.put(None)
                            return
                        body += chunk
                        remaining -= len(chunk)
                    self.inbox.put(json.loads(body.decode("utf-8")))
            except Exception:
                self.inbox.put(None)

        self.reader = threading.Thread(target=loop, daemon=True)
        self.reader.start()

    def _read_message(self, timeout: float) -> dict:
        try:
            msg = self.inbox.get(timeout=timeout)
        except queue.Empty:
            raise EngineError("таймаут ожидания ответа движка")
        if msg is None:
            raise EngineError("движок закрыл поток")
        return msg

    def _wait_response(self, rid: int, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise EngineError("таймаут ответа движка")
            msg = self._read_message(left)
            if msg.get("id") == rid:
                if "error" in msg:
                    raise EngineError(str(msg["error"]))
                return msg
            # уведомления (publishDiagnostics и пр.) пропускаем

    # ---------- публичный API ----------
    def check(self, files: dict[str, bytes]) -> dict:
        """Проверить набор файлов. Возвращает {"fileinfos": [{"path", "diagnostics"}]}."""
        with self.lock:
            for attempt in (1, 2):
                try:
                    self._ensure()
                    return self._check_inner(files)
                except Exception as e:
                    if attempt == 2:
                        raise
                    print(f"[engine] retry after error: {e}", flush=True)
                    self._restart()

    def _check_inner(self, files: dict[str, bytes]) -> dict:
        result = {"fileinfos": []}
        tag = uuid.uuid4().hex[:8]
        for name, data in files.items():
            safe = Path(name).name
            target = self.work_dir / f"{tag}_{safe}"
            target.write_bytes(data)
            uri = target.as_uri()
            try:
                self._send_notify("textDocument/didOpen", {"textDocument": {
                    "uri": uri, "languageId": "bsl", "version": 1,
                    "text": data.decode("utf-8", "replace"),
                }})
                rid = self._send_request("textDocument/diagnostic", {"textDocument": {"uri": uri}})
                resp = self._wait_response(rid, self.request_timeout)
                items = resp.get("result", {}).get("items") or []
                result["fileinfos"].append({
                    "path": uri,
                    "mdiRef": uri,
                    "diagnostics": [self._convert(item) for item in items],
                })
            finally:
                try:
                    self._send_notify("textDocument/didClose", {"textDocument": {"uri": uri}})
                except Exception:
                    pass
                target.unlink(missing_ok=True)
        return result

    @staticmethod
    def _convert(item: dict) -> dict:
        code = item.get("code")
        if isinstance(code, dict):
            code = code.get("left") or code.get("right")
        severity = item.get("severity")
        return {
            "code": code,
            "severity": SEVERITY.get(severity, "Information"),
            "message": item.get("message"),
            "range": item.get("range") or {"start": {"line": 0, "character": 0}},
        }

    def warmup(self) -> None:
        """Поднять процесс и загрузить платформенный контекст заранее."""
        with self.lock:
            self._ensure()

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None
