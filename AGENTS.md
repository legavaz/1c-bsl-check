# AGENTS.md

Инструкции для агента по репозиторию `1c-bsl-check`.

## Окружение (прочитать первым)

- **Docker НЕ локальный.** Docker Desktop на Windows не используется.
- Docker работает **внутри VM VirtualBox**:
  - VM: host `kali` = `192.168.1.51`, `Kali GNU/Linux Rolling`;
  - служба `docker` активна, пользователь `kali` в группе `docker`;
  - `sudo` требует пароль (NOPASSWD не настроен).
- SSH-доступ: `ssh kali@kali`, ключ `C:\Users\lega\.ssh\opencode_vm`.
- Секреты (токен сервиса, пароли) — в `DEPLOY.local.md` рядом с проектом, вне git.

## Как выполнять docker-команды

Только на VM через SSH. Через Git bash, чтобы PowerShell не портил кавычки:

```powershell
& "C:\Program Files\Git\usr\bin\bash.exe" -lc "ssh -i /c/Users/lega/.ssh/opencode_vm kali@kali 'docker ps'"
```

Правила кавычек:
- внешняя PowerShell-строка — в двойных кавычках;
- удалённая команда — в одинарных;
- не встраивать двойные кавычки внутрь;
- избегать `|` внутри аргументов (`grep -e A -e B`).

Если команда содержит кавычки и кириллицу, надёжнее собрать её локально, закодировать
в base64 и выполнить на VM: `ssh kali@kali 'echo <base64> | base64 -d | bash'`.

## Что это за проект

Сервис проверки кода 1С (BSL). Состав:

| Путь | Что это | Статус |
|---|---|---|
| `bsl-server/` | образ BSL Language Server, batch-проверка каталогов, hbk | действующий |
| `bsl-api/` | HTTP-сервис: API, журнал, статистика, `/ui`, Swagger | действующий, стек `bsl` в Portainer |
| `bsl-mcp/` | MCP «BSL check lega» для OpenCode | действующий |

## Ключевые факты

- Сервис: `http://192.168.1.51:8080`, стек `bsl`, образ `bsl-api:1.0.4`.
- Страницы: `/ui` (журнал и аналитика), `/docs` (Swagger), `/health`.
- Авторизация: `Authorization: Bearer <BSL_SERVICE_TOKEN>`, токен в `DEPLOY.local.md`.
- Обязательное поле `user` (до 150), необязательное `ticket` (до 50).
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
  `/home/kali/bsl-docker/config`, журнал — в томе `bsl-data` (`/data/journal.db`).

```bash
cd /home/kali/bsl-api
docker build -t bsl-api:1.0.4 .
python3 deploy-portainer.py --url http://localhost:9000 --user opencode \
  --password-file /home/kali/.portainer.pass --token-file /home/kali/bsl-api/.token \
  --compose docker-compose.yml --stack bsl
bash tests/run-smoke-remote.sh
```
