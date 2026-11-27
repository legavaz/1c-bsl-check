# 1c-bsl-check — проверка кода 1С (BSL)

Центральный сервис проверки модулей 1С на языке BSL: HTTP API, журнал проверок с аналитикой
и MCP-инструмент для агентов. Движок — BSL Language Server, запускается в Docker на VM.

```
разработчик (curl/PowerShell)        OpenCode (MCP «BSL check lega»)
          │                                     │
          └───────────────┬─────────────────────┘
                          ▼  Authorization: Bearer <токен>
              ┌───────────────────────────────────┐
              │ bsl-api (FastAPI, Portainer)      │
              │  /check · /check/file · /ui       │
              │  журнал SQLite, статистика        │
              │     └─ BSL Language Server 1.0.7  │
              │        + hbk платформы 1С         │
              └───────────────────────────────────┘
```

## Состав репозитория

| Путь | Что это |
|---|---|
| `bsl-server/` | образ BSL Language Server, batch-проверка каталогов (`bsl.sh`, `bsl-check.sh`), обновление hbk |
| `bsl-api/` | HTTP-сервис: API, журнал, статистика, страница `/ui`, Swagger |
| `bsl-mcp/` | MCP-сервер «BSL check lega» для OpenCode (HTTP-клиент к `bsl-api`) |
| `INSTALL.md` | установка с нуля: сервер → сервис → MCP |
| `TASK.md` | состояние задачи, решения и открытые вопросы |

## Быстрый старт

Установка описана в `INSTALL.md`. Кратко:

```bash
# 1. на VM: собрать образ движка
cd /home/kali/bsl-docker && docker build -t bsl-language-server:latest .

# 2. на VM: собрать и развернуть сервис (стек bsl в Portainer)
cd /home/kali/bsl-api && docker build -t bsl-api:1.0.2 .
```

Проверка:

```bash
curl http://192.168.1.51:8080/health
```

Затем откройте `http://192.168.1.51:8080/ui` (журнал и аналитика) или
`http://192.168.1.51:8080/docs` (Swagger).

## Возможности

- проверка текста и файлов `.bsl`/`.os`;
- ошибки и предупреждения отдельно, плюс текстовый отчёт;
- обязательное поле `user` и необязательный `ticket` (номер задачи Jira);
- журнал за 30 дней с разбивкой по пользователям и тикетам;
- type-aware диагностики по hbk платформы 8.3.27.2342;
- MCP-инструмент `check_bsl` с автоматической подстановкой пользователя.

## Документация

| Тема | Документ |
|---|---|
| Установка с нуля | `INSTALL.md` |
| API, журнал, деплой | `bsl-api/README.md` |
| Все адреса и эндпоинты | `bsl-api/WEB-PAGES.md` |
| MCP-инструмент | `bsl-mcp/README.md` |
| Batch-проверка, образ, hbk | `bsl-server/README.md` |
| Правила работы агента | `AGENTS.md` |

## Связанный репозиторий

Сервер 1С:Предприятие 8.3 в Docker — отдельный проект `docker-1c-server`.
