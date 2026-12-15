"""BSL check service: POST /check (текст) и POST /check/file (файл .bsl), журнал и веб-страница."""

import hmac
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from .engine import EngineError, LspEngine
from .journal import TICKET_MAX, USER_MAX, Journal
from .normalize import normalize
from .tokens import TOKEN_NAME_MAX, TokenStore

TOKEN = os.environ.get("BSL_SERVICE_TOKEN", "")
MAX_BYTES = int(os.environ.get("BSL_MAX_BYTES", str(2 * 1024 * 1024)))
TIMEOUT_SEC = int(os.environ.get("BSL_TIMEOUT_SEC", "120"))
RETENTION_DAYS = int(os.environ.get("BSL_RETENTION_DAYS", "30"))
CONFIG = os.environ.get("BSL_CONFIG", "/config/.bsl-language-server.json")
JAVA_OPTS = os.environ.get("BSL_JAVA_OPTS", "-Xmx2g -XX:+UseSerialGC").split()
JIRA_BASE_URL = os.environ.get("BSL_JIRA_BASE_URL", "")
JAR = "/opt/bsl/bsl-language-server.jar"
WORK = Path(os.environ.get("BSL_WORK", "/tmp/bsl"))
DATA = Path(os.environ.get("BSL_DATA", "/data"))
# lsp — тёплый движок (быстро), batch — разовый java -jar analyze (медленно, но без долгой памяти)
ENGINE_MODE = os.environ.get("BSL_ENGINE", "lsp").strip().lower()
ENGINE_WORK = Path(os.environ.get("BSL_ENGINE_WORK", "/tmp/bsl-engine"))

if not TOKEN:
    raise RuntimeError("BSL_SERVICE_TOKEN не задан")

FILENAME_RE = re.compile(r"^[\w .\-]{1,120}\.(bsl|os)$", re.IGNORECASE)
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

app = FastAPI(title="BSL check service", version="1.0.5")
journal = Journal(DATA / "journal.db", RETENTION_DAYS)
tokens = TokenStore(DATA / "tokens.db")
WORK.mkdir(parents=True, exist_ok=True)
engine = LspEngine(ENGINE_WORK, CONFIG, JAVA_OPTS, startup_timeout=180,
                   request_timeout=TIMEOUT_SEC)


@app.on_event("startup")
def warmup_engine() -> None:
    if ENGINE_MODE != "lsp":
        return

    def run() -> None:
        try:
            engine.warmup()
        except Exception:
            pass  # первый запрос попробует ещё раз

    threading.Thread(target=run, daemon=True).start()


bearer = HTTPBearer(
    auto_error=False,
    description="Мастер-токен BSL_SERVICE_TOKEN или персональный токен из /api/tokens",
)


@dataclass(frozen=True)
class AuthContext:
    kind: str  # "master" | "token"
    user: str | None = None
    token_id: int | None = None


def require_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> AuthContext:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="нужен заголовок Authorization: Bearer <token>")
    raw = credentials.credentials
    if hmac.compare_digest(raw.encode("utf-8"), TOKEN.encode("utf-8")):
        return AuthContext(kind="master")
    row = tokens.find_active(raw)
    if row is None:
        raise HTTPException(status_code=401, detail="неверный токен")
    return AuthContext(kind="token", user=row["user"], token_id=row["id"])


def require_master(auth: AuthContext = Depends(require_auth)) -> AuthContext:
    if auth.kind != "master":
        raise HTTPException(status_code=403, detail="нужен мастер-токен (BSL_SERVICE_TOKEN)")
    return auth


def resolve_user(raw: str | None, auth: AuthContext) -> str:
    """Для персонального токена user берётся из токена; несовпадение — 403."""
    if auth.kind == "token":
        provided = (raw or "").strip()
        if provided and provided != auth.user:
            raise HTTPException(status_code=403,
                                detail="user не совпадает с владельцем токена")
        return auth.user or ""
    return clean_user(raw)


def clean_user(raw: str | None) -> str:
    """Обязательное имя пользователя: до 150 символов, без управляющих символов."""
    value = (raw or "").strip()
    if not value:
        raise HTTPException(status_code=422, detail="поле user обязательно")
    if len(value) > USER_MAX:
        raise HTTPException(status_code=422, detail=f"поле user длиннее {USER_MAX} символов")
    if CONTROL_RE.search(value):
        raise HTTPException(status_code=422, detail="поле user содержит недопустимые символы")
    return value


def clean_ticket(raw: str | None) -> str:
    """Необязательный номер задачи: до 50 символов, пустое значение = не указан."""
    value = (raw or "").strip()
    if len(value) > TICKET_MAX:
        raise HTTPException(status_code=422, detail=f"поле ticket длиннее {TICKET_MAX} символов")
    if CONTROL_RE.search(value):
        raise HTTPException(status_code=422, detail="поле ticket содержит недопустимые символы")
    return value


def clean_token_name(raw: str | None) -> str:
    """Необязательное имя (комментарий) токена: до 100 символов."""
    value = (raw or "").strip()
    if len(value) > TOKEN_NAME_MAX:
        raise HTTPException(status_code=422, detail=f"поле name длиннее {TOKEN_NAME_MAX} символов")
    if CONTROL_RE.search(value):
        raise HTTPException(status_code=422, detail="поле name содержит недопустимые символы")
    return value


def check_filename(name: str) -> str:
    base = Path(name).name
    if not FILENAME_RE.match(base):
        raise HTTPException(status_code=400, detail="допустимы только имена *.bsl и *.os")
    return base


def run_bsl(files: dict[str, bytes]) -> dict:
    if ENGINE_MODE == "lsp":
        try:
            return engine.check(files)
        except EngineError as e:
            raise HTTPException(status_code=504, detail=f"движок BSL: {e}")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"движок BSL: {e}")
    return run_bsl_batch(files)


def run_bsl_batch(files: dict[str, bytes]) -> dict:
    job = WORK / uuid.uuid4().hex
    src, out = job / "src", job / "out"
    src.mkdir(parents=True)
    out.mkdir()
    try:
        for name, data in files.items():
            (src / name).write_bytes(data)
        cmd = ["java", *JAVA_OPTS, "-jar", JAR, "analyze",
               "-c", CONFIG, "-s", str(src), "-r", "json", "-o", str(out)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=TIMEOUT_SEC, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=504, detail=f"превышен таймаут {TIMEOUT_SEC} с")
        report_path = out / "bsl-json.json"
        if proc.returncode != 0 or not report_path.exists():
            tail = (proc.stderr or proc.stdout)[-800:]
            raise HTTPException(status_code=500, detail=f"ошибка анализа: {tail}")
        return json.loads(report_path.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(job, ignore_errors=True)


def do_check(request: Request, files: dict[str, bytes], source: str,
             user: str, ticket: str) -> dict:
    started = time.monotonic()
    size = sum(len(b) for b in files.values())
    if size > MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"размер больше {MAX_BYTES} байт")
    if size == 0:
        raise HTTPException(status_code=400, detail="пустой вход")
    client = request.client.host if request.client else None
    filename = ", ".join(files)
    try:
        result = normalize(run_bsl(files))
        status = "ok"
    except HTTPException as e:
        journal.add({"client": client, "source": source, "filename": filename,
                     "size": size, "status": f"error:{e.status_code}", "user": user,
                     "ticket": ticket,
                     "duration_ms": int((time.monotonic() - started) * 1000)})
        raise
    duration_ms = int((time.monotonic() - started) * 1000)
    journal.add({
        "client": client, "source": source, "filename": filename, "size": size,
        "status": status, "valid": result["valid"], "user": user, "ticket": ticket,
        "errors": result["summary"]["errors"], "warnings": result["summary"]["warnings"],
        "info": result["summary"]["info"], "hints": result["summary"]["hints"],
        "duration_ms": duration_ms, "top_codes": result["top_codes"],
    })
    result["duration_ms"] = duration_ms
    result["files"] = list(files)
    result["user"] = user
    result["ticket"] = ticket or None
    return result


class TextCheck(BaseModel):
    filename: str = Field(default="Module.bsl", max_length=120)
    text: str = Field(min_length=1)
    user: str | None = Field(
        default=None, max_length=USER_MAX,
        description="Имя пользователя: обязательно для мастер-токена; для персонального берётся из токена",
    )
    ticket: str | None = Field(default=None, max_length=TICKET_MAX,
                               description="Номер задачи в Jira (необязательно), до 50 символов")


class TokenCreate(BaseModel):
    user: str = Field(min_length=1, max_length=USER_MAX,
                      description="Владелец токена (подставляется в user проверок)")
    name: str | None = Field(default=None, max_length=TOKEN_NAME_MAX,
                             description="Комментарий/название токена (необязательно)")
    enabled: bool = Field(default=True,
                          description="Сразу включить токен в рабочий пул")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "retention_days": RETENTION_DAYS, "timeout_sec": TIMEOUT_SEC,
            "max_bytes": MAX_BYTES, "user_max": USER_MAX, "ticket_max": TICKET_MAX,
            "jira_base_url": JIRA_BASE_URL, "engine": ENGINE_MODE,
            "engine_alive": engine.alive() if ENGINE_MODE == "lsp" else False,
            "personal_tokens": True}


@app.post("/check")
def check_text(body: TextCheck, request: Request,
               auth: AuthContext = Depends(require_auth)) -> dict:
    name = check_filename(body.filename)
    user = resolve_user(body.user, auth)
    ticket = clean_ticket(body.ticket)
    return do_check(request, {name: body.text.encode("utf-8")}, source="text",
                    user=user, ticket=ticket)


@app.post("/check/file")
async def check_file(
    request: Request,
    file: UploadFile = File(...),
    user: str | None = Form(
        None,
        description="Имя пользователя: обязательно для мастер-токена; для персонального берётся из токена",
    ),
    ticket: str | None = Form(None, description="Номер задачи в Jira (необязательно), до 50 символов"),
    auth: AuthContext = Depends(require_auth),
) -> dict:
    name = check_filename(file.filename or "Module.bsl")
    clean_u = resolve_user(user, auth)
    clean_t = clean_ticket(ticket)
    data = await file.read(MAX_BYTES + 1)
    return do_check(request, {name: data}, source="file", user=clean_u, ticket=clean_t)


@app.get("/api/journal")
def api_journal(limit: int = 100, offset: int = 0,
                user: str | None = None, ticket: str | None = None,
                auth: AuthContext = Depends(require_auth)) -> list[dict]:
    limit = max(1, min(limit, 500))
    return journal.list(limit=limit, offset=max(0, offset),
                        user=(user or "").strip() or None,
                        ticket=(ticket or "").strip() or None)


@app.get("/api/stats")
def api_stats(days: int = 30, user: str | None = None, ticket: str | None = None,
              auth: AuthContext = Depends(require_auth)) -> dict:
    return journal.stats(days=max(1, min(days, RETENTION_DAYS)),
                         user=(user or "").strip() or None,
                         ticket=(ticket or "").strip() or None)


@app.post("/api/tokens", status_code=201)
def create_token(body: TokenCreate, auth: AuthContext = Depends(require_master)) -> dict:
    user = clean_user(body.user)
    name = clean_token_name(body.name)
    return tokens.create(user=user, name=name, created_by=auth.kind, enabled=body.enabled)


@app.get("/api/tokens")
def list_tokens(auth: AuthContext = Depends(require_master)) -> list[dict]:
    return tokens.list()


@app.post("/api/tokens/{token_id}/enable")
def enable_token(token_id: int, auth: AuthContext = Depends(require_master)) -> dict:
    row = tokens.set_enabled(token_id, True)
    if row is None:
        raise HTTPException(status_code=404, detail="токен не найден")
    return row


@app.post("/api/tokens/{token_id}/disable")
def disable_token(token_id: int, auth: AuthContext = Depends(require_master)) -> dict:
    row = tokens.set_enabled(token_id, False)
    if row is None:
        raise HTTPException(status_code=404, detail="токен не найден")
    return row


@app.delete("/api/tokens/{token_id}")
def delete_token(token_id: int, auth: AuthContext = Depends(require_master)) -> dict:
    if not tokens.delete(token_id):
        raise HTTPException(status_code=404, detail="токен не найден")
    return {"deleted": True, "id": token_id}


@app.get("/ui", response_class=HTMLResponse)
def ui() -> str:
    return (Path(__file__).parent / "ui.html").read_text(encoding="utf-8")
