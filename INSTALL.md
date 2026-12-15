# Установка проекта «1c-bsl-check» с нуля

Пошаговое руководство: от пустой VM до работающей проверки BSL из OpenCode.
Подробности по каждой части — в README соответствующих каталогов (ссылки в конце).

Секреты (токен сервиса, пароли) берутся из `DEPLOY.local.md` — он вне git.

---

## 0. Требования

| Что | Где | Проверка |
|---|---|---|
| VM `ubuntu-server` с Docker, `192.168.1.62` | VMware | `ssh lega@192.168.1.62 'docker ps'` |
| SSH-ключ | `C:\Users\lega\.ssh\opencode_vm` | `ssh -i ... lega@192.168.1.62 hostname` |
| Git for Windows (даёт `ssh.exe`, `scp.exe`) | Windows | `Test-Path 'C:\Program Files\Git\usr\bin\ssh.exe'` |
| Node.js 18+ | Windows (клиент MCP) | `node --version` |
| Пакеты BSL LS (`.deb` или готовый jar) | `1с install - deb/` | — |
| Платформа 1С (hbk) | `C:\Program Files\1cv8\8.3.27.2342\bin` | 80 файлов `*.hbk` |
| Portainer | VM, `http://192.168.1.62:9000` | вход `opencode` |

Порядок установки: **сервер → сервис API → MCP**. Каждый этап заканчивается проверкой.

---

## 1. Сервер BSL (движок)

Каталог на VM: `/home/kali/bsl-docker`.

### 1.1. Собрать образ

```bash
# на Windows (Git bash): скопировать jar
scp -i /c/Users/lega/.ssh/opencode_vm \
  "/c/tools/bsl/bsl-language-server.jar" \
  lega@192.168.1.62:/home/kali/bsl-docker/dist/
```

```bash
# на VM
cd /home/kali/bsl-docker
docker build -t bsl-language-server:latest .
docker run --rm bsl-language-server:latest version    # ожидаем: version: 1.0.7
```

Если jar нет — его можно взять из `.deb`-пакетов в `1с install - deb/` или скачать релиз.

### 1.2. Скопировать платформу (hbk) для type-aware проверок

```powershell
# на Windows
cd "D:\project\1c-bsl-check\bsl-server"
.\sync-platform-hbk.ps1                        # версия 8.3.27.2342 по умолчанию
.\sync-platform-hbk.ps1 -Version 8.3.27.2214
```

Скрипт кладёт `*.hbk` в `/home/kali/bsl-platform/bin` и перезапускает `bsl-api`, если он есть.

Проверка:

```bash
ssh lega@192.168.1.62 'ls /home/kali/bsl-platform/bin | wc -l'   # 80
```

### 1.3. Проверить batch-проверку (необязательно)

```bash
cd /home/kali/bsl-docker
./bsl.sh version
./bsl-check.sh <каталог_с_.bsl> json console
```

Отчёты — в `/srv/bsl-reports`. Исходники `E:\rep` подключаются через SMB-шару: `/srv/rep`
(настройка — `bsl-server/README.md`, раздел 4).

> В batch-режиме hbk не монтируются: проверка идёт без платформенного контекста.
> Type-aware работает в сервисе `bsl-api` (этап 2).

---

## 2. Сервис проверки и веб-интерфейс

Каталог на VM: `/home/kali/bsl-api`. Образ: `bsl-api:1.0.5`, стек Portainer: `bsl`.

### 2.1. Скопировать файлы и собрать образ

```bash
# на Windows
scp -r "D:\project\1c-bsl-check\bsl-api" lega@192.168.1.62:/home/kali/
```

```bash
# на VM
cd /home/kali/bsl-api
docker build -t bsl-api:1.0.5 .
```

### 2.2. Задать токен

Токен — одна строка, общая для команды. Значение храните в `DEPLOY.local.md`.

```bash
# на VM: токен для скриптов и деплоя
printf '%s' '<ТОКЕН>' > /home/kali/bsl-api/.token
chmod 600 /home/kali/bsl-api/.token
```

На Windows тот же токен нужен MCP:

```powershell
[Environment]::SetEnvironmentVariable('BSL_SERVICE_TOKEN', '<ТОКЕН>', 'User')
```

### 2.3. Развернуть стек

**Вариант А — Portainer UI.** Stacks → Add stack → имя `bsl` → Web editor → вставить
содержимое `bsl-api/docker-compose.yml` → **Environment variables** → `BSL_SERVICE_TOKEN` = токен →
Deploy the stack.

**Вариант Б — через API** (с VM, нужны файлы с паролем и токеном, chmod 600):

```bash
cd /home/kali/bsl-api
python3 deploy-portainer.py \
  --url http://localhost:9000 --user opencode \
  --password-file /home/kali/.portainer.pass \
  --token-file /home/kali/bsl-api/.token \
  --compose docker-compose.yml --stack bsl
```

### 2.4. Проверить сервис

```bash
curl http://192.168.1.62:8080/health
```

Ожидаем `{"status":"ok", … "user_max":150, "ticket_max":50, "engine":"lsp", "engine_alive":true …}`.
`engine_alive` может быть `false` первые секунды после старта — движок поднимается в фоне.

Затем:

```bash
cd /home/kali/bsl-api
bash tests/run-smoke-remote.sh      # полный смоук-тест, токен берётся из .token
bash tests/tokens-smoke.sh "$(cat .token)"   # персональные токены и рабочий пул
```

Открыть в браузере:
- `http://192.168.1.62:8080/ui` — журнал и аналитика (ввести токен);
- `http://192.168.1.62:8080/docs` — Swagger (кнопка Authorize).

### 2.5. Необязательные настройки

| Переменная | По умолчанию | Смысл |
|---|---|---|
| `BSL_PORT` | `8080` | внешний порт |
| `BSL_MAX_BYTES` | 2 МБ | максимальный размер модуля |
| `BSL_TIMEOUT_SEC` | `120` | таймаут проверки |
| `BSL_RETENTION_DAYS` | `30` | срок хранения журнала |
| `BSL_JIRA_BASE_URL` | пусто | адрес Jira для ссылок на тикеты в `/ui` |
| `BSL_ENGINE` | `lsp` | `lsp` — тёплый движок (быстро), `batch` — разовый запуск |

### 2.6. Персональные токены и рабочий пул

Мастер-токен `BSL_SERVICE_TOKEN` управляет персональными токенами через `/api/tokens`:

```bash
# создать токен для пользователя lega (сразу включается в рабочий пул)
curl -s -X POST http://192.168.1.62:8080/api/tokens \
  -H "Authorization: Bearer $BSL_SERVICE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"user":"lega","name":"ноутбук"}'

curl -s http://192.168.1.62:8080/api/tokens -H "Authorization: Bearer $BSL_SERVICE_TOKEN"
curl -s -X POST http://192.168.1.62:8080/api/tokens/<id>/disable -H "Authorization: Bearer $BSL_SERVICE_TOKEN"
curl -s -X POST http://192.168.1.62:8080/api/tokens/<id>/enable  -H "Authorization: Bearer $BSL_SERVICE_TOKEN"
curl -s -X DELETE http://192.168.1.62:8080/api/tokens/<id> -H "Authorization: Bearer $BSL_SERVICE_TOKEN"
```

Токен привязан к `user`: при вызове `/check` с ним поле `user` можно не передавать, а переданное чужое имя вернёт `403`.
Значение токена показывается один раз; в `/data/tokens.db` хранится только SHA-256-хэш.
Отключённый токен (`disable` или `enabled: false` при создании) получает `401` до `enable`.

---

## 3. MCP для OpenCode

Каталог: `D:\project\1c-bsl-check\bsl-mcp` (Windows). Имя сервера в протоколе — «BSL check lega».

### 3.1. Зависимости

```powershell
cd "D:\project\1c-bsl-check\bsl-mcp"
npm install
```

### 3.2. Переменные окружения

```powershell
[Environment]::SetEnvironmentVariable('BSL_SERVICE_TOKEN', '<ТОКЕН>', 'User')
# при необходимости:
[Environment]::SetEnvironmentVariable('BSL_SERVICE_URL', 'http://192.168.1.62:8080', 'User')
```

Имя пользователя для журнала MCP определяет сам (`USERNAME` Windows). Переопределить:
`BSL_USER`.

### 3.3. Подключить в OpenCode

`C:\Users\lega\.config\opencode\opencode.jsonc`:

```json
"bsl-check": {
  "type": "local",
  "command": ["node", "E:\\project\\1c-bsl-check\\bsl-mcp\\server.mjs"],
  "enabled": true
}
```

Можно вместо глобального конфига положить в `opencode.json` проекта.

### 3.4. Перезапустить OpenCode

Важно: процесс MCP получает переменные окружения только при старте. Если токен добавлен
после запуска OpenCode, MCP будет работать без токена (ошибка «не задан BSL_SERVICE_TOKEN»).

### 3.5. Проверить

Попросить агента проверить модуль или вызвать инструмент `bsl-check_check_bsl`:

```json
{ "filename": "Тест.bsl", "text": "Процедура А()\nКонецПроцедуры\n", "ticket": "ERP-1" }
```

Ожидаем `ok: true`, поля `user`, `ticket`, `duration_ms`.

---

## 4. Чек-лист «всё поднялось»

| Проверка | Команда / действие | Ожидаемо |
|---|---|---|
| Образ BSL | `docker run --rm bsl-language-server:latest version` | `1.0.7` |
| hbk на VM | `ls /home/kali/bsl-platform/bin \| wc -l` | `80` |
| Сервис жив | `curl http://192.168.1.62:8080/health` | `status: ok` |
| Авторизация | запрос без токена | `401` |
| Проверка работает | текст с ошибкой через `/check` | `valid: false`, есть `errors` |
| Обязательный `user` | запрос без `user` | `422` |
| Журнал | `http://192.168.1.62:8080/ui` | есть записи |
| Swagger | `http://192.168.1.62:8080/docs` | кнопка Authorize |
| MCP | вызов `check_bsl` из OpenCode | `ok: true`, `user` заполнен |
| Персональные токены | `POST /api/tokens` с мастер-токеном → `/check` персональным токеном | `201`; `/check 200`, `user` = владелец |

---

## 5. Частые проблемы при установке

| Симптом | Причина / решение |
|---|---|
| `Permission denied /reports/...` | запуск не под нужным uid; в `bsl.sh` уже `--user $(id -u):$(id -g)` |
| `No 1C platform installations found` | hbk не примонтированы (batch-режим) либо пустой `/opt/1c/bin` в `bsl-api` |
| MCP: «не задан BSL_SERVICE_TOKEN» | OpenCode запущен до установки переменной — перезапустить |
| MCP: `HTTP 401` | токен в переменной не совпадает с токеном стека, либо персональный токен отключён |
| `403` на `/api/tokens` | управление пулом доступно только мастер-токену `BSL_SERVICE_TOKEN` |
| `403 user не совпадает с владельцем токена` | персональный токен привязан к `user`: не передавайте `user` или укажите владельца (для MCP — `BSL_USER`) |
| `422` без поля в ответе | не передан `user` или превышены длины (`user` 150, `ticket` 50) |
| Порт 8080 занят | задать `BSL_PORT` в стеке и обновить стек |
| `useradd: UID 1000 is not unique` | в Dockerfile не должно быть `-u 1000` |
| Проверка идёт ~20 с | включён `BSL_ENGINE=batch`; для скорости верните `lsp` |
| Первая проверка ~4 с, далее 40–60 мс | норма для тёплого движка |
| `UnknownMember` не срабатывает | в рабочем каталоге нет локального `.bsl-language-server.json` (сервис кладёт его сам) |

---

## 6. Где подробности

| Тема | Документ |
|---|---|
| Сервер 1С (отдельный проект) | `README.md` |
| BSL batch, образ, SMB, hbk | `bsl-server/README.md` |
| API, журнал, статистика, деплой | `bsl-api/README.md` |
| Все адреса и эндпоинты | `bsl-api/WEB-PAGES.md` |
| MCP-инструмент и настройки | `bsl-mcp/README.md` |
| Окружение и правила работы агента | `AGENTS.md` |
