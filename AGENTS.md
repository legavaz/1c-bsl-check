# AGENTS.md

Инструкции для агента по репозиторию `1c-bsl-check`.

## Окружение (прочитать первым)

- **Docker НЕ локальный.** Docker Desktop на Windows не используется.
- Docker работает **внутри VM VirtualBox**:
  - VM: host `ubuntu-server` = `192.168.1.62`, `Ubuntu 26.04 LTS`;
  - служба `docker` активна, но Docker требует `sudo` (пользователь `lega` в группе `docker` не состоит);
  - `sudo` требует пароль (NOPASSWD не настроен).
- SSH-доступ: `ssh lega@192.168.1.62`, ключ `C:\Users\lega\.ssh\opencode_vm`.
- Секреты (токен сервиса, пароли) — в `DEPLOY.local.md` рядом с проектом, вне git.

## Как выполнять docker-команды

Только на VM через SSH. Через Git bash, чтобы PowerShell не портил кавычки:

```powershell
& "C:\Program Files\Git\usr\bin\bash.exe" -lc "ssh -i /c/Users/lega/.ssh/opencode_vm lega@192.168.1.62 'docker ps'"
```

Правила кавычек:
- внешняя PowerShell-строка — в двойных кавычках;
- удалённая команда — в одинарных;
- не встраивать двойные кавычки внутрь;
- избегать `|` внутри аргументов (`grep -e A -e B`).

Если команда содержит кавычки и кириллицу, надёжнее собрать её локально, закодировать
в base64 и выполнить на VM: `ssh lega@192.168.1.62 'echo <base64> | base64 -d | bash'`.

## Что это за проект

Сервис проверки кода 1С (BSL). Состав:

| Путь | Что это | Статус |
|---|---|---|
| `bsl-server/` | образ BSL Language Server, batch-проверка каталогов, hbk | действующий |
| `bsl-api/` | HTTP-сервис: API, журнал, статистика, `/ui`, Swagger | действующий, стек `bsl` в Portainer |
| `bsl-mcp/` | MCP «BSL check lega» для OpenCode | действующий |

## Ключевые факты

- Сервис: `http://192.168.1.62:8080`, стек `bsl`, образ `bsl-api:1.0.5`.
- Страницы: `/ui` (журнал и аналитика), `/docs` (Swagger), `/health`.
- Авторизация: `Authorization: Bearer <токен>` — мастер-токен `BSL_SERVICE_TOKEN` (из `DEPLOY.local.md`) или персональный токен из `/api/tokens`.
- Обязательное поле `user` (до 150) для мастер-токена; для персонального `user` берётся из токена (чужое имя — `403`). Необязательное `ticket` (до 50).
- Персональные токены: `POST /api/tokens` (только мастер-токен) создаёт токен, привязанный к `user`, и сразу включает его в рабочий пул; `GET /api/tokens`, `POST /api/tokens/{id}/enable|disable`, `DELETE /api/tokens/{id}`. Хранятся в `/data/tokens.db` (SHA-256-хэш, том `bsl-data`).
- Журнал: SQLite, 30 дней, текст кода не сохраняется.
- Движок: один долгоживущий процесс BSL LS (`lsp`, `app/engine.py`); первая проверка после старта ~4 с, дальше 40–60 мс. Режим `BSL_ENGINE=batch` (~20 с на вызов) — только для отката.
- MCP: `npm install` в `bsl-mcp`, переменная `BSL_SERVICE_TOKEN`, перезапуск OpenCode обязателен.

## Деплой на VM

- Каталог `/home/kali/bsl-api` на VM — **не git-клон**: изменённые файлы копируются вручную
  (`scp`), затем образ пересобирается. После правок в репозитории синхронизируйте файлы,
  иначе стенд разойдётся с `main`.
- Пароль Portainer на VM **не хранится**. Перед деплоем создайте файл из `DEPLOY.local.md`,
  после деплоя удалите:

  ```bash
  umask 077; printf %s '<пароль>' > /home/kali/.portainer.pass
  # ... deploy-portainer.py ...
  rm -f /home/kali/.portainer.pass
  ```

- Токен сервиса для смоук-теста — `/home/kali/bsl-api/.token` (chmod 600).
- Пути на VM: hbk платформы `/home/kali/bsl-platform/bin`, конфиг правил
  `/home/kali/bsl-docker/config`, журнал — в томе `bsl-data` (`/data/journal.db`), пул токенов — `/data/tokens.db`.

```bash
cd /home/kali/bsl-api
sudo docker build -t bsl-api:1.0.5 .
# обновление стека через Portainer API на текущей VM падает (client version 1.42 is too old),
# поэтому контейнер пересоздаётся вручную:
sudo docker rm -f bsl-api
sudo docker run -d --name bsl-api --restart unless-stopped -p 8080:8080 \
  --env-file /home/kali/bsl-api/.env \
  -v /home/kali/bsl-docker/config:/config:ro \
  -v /home/kali/bsl-platform/bin:/opt/1c/bin:ro \
  -v bsl_bsl-data:/data --memory 4g bsl-api:1.0.5
bash tests/run-smoke-remote.sh
bash tests/tokens-smoke.sh "$(cat /home/kali/bsl-api/.token)"
```

- На VM `/home/kali/bsl-api/.env` (chmod 600) хранит `BSL_*` и мастер-токен для `docker run --env-file`;
  в git и в образ не попадает (`.dockerignore`). Docker требует `sudo`.
