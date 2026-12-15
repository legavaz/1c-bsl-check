#!/usr/bin/env bash
# Смоук-тест персональных токенов (создание, рабочий пул, вкл/выкл, удаление).
# Запуск на VM: bash tokens-smoke.sh <master-token> [port]
# Мастер-токен передаётся аргументом и нигде не сохраняется.
set -uo pipefail

MASTER="${1:?нужен мастер-токен}"
PORT="${2:-8080}"
BASE="http://localhost:${PORT}"
AUTH_M="Authorization: Bearer ${MASTER}"
U="smoke-token-user"
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

echo "== health (personal_tokens=true)"
curl -s "${BASE}/health" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("personal_tokens:", d.get("personal_tokens"))'

echo "== создание токена (ожидаем 201)"
CREATE_CODE="$(curl -s -o "${TMP}/create.json" -w '%{http_code}' -X POST "${BASE}/api/tokens" -H "${AUTH_M}" -H 'Content-Type: application/json' -d "{\"user\":\"${U}\",\"name\":\"smoke-tokens\"}")"
TOK="$(python3 -c 'import json; print(json.load(open("'"${TMP}"'/create.json", encoding="utf-8"))["token"])')"
TID="$(python3 -c 'import json; print(json.load(open("'"${TMP}"'/create.json", encoding="utf-8"))["id"])')"
echo "code=${CREATE_CODE} id=${TID} prefix=${TOK:0:8}..."
if [ -z "${TOK}" ] || [ -z "${TID}" ]; then echo "не удалось создать токен"; exit 1; fi
AUTH_T="Authorization: Bearer ${TOK}"

echo "== список токенов без секретов (ожидаем secret_fields: [] и enabled: True)"
curl -s "${BASE}/api/tokens" -H "${AUTH_M}" | python3 -c 'import json,sys; items=json.load(sys.stdin); bad=[k for i in items for k in ("token","token_hash") if k in i]; item=[i for i in items if i.get("id")=='"${TID}"']; print("count:", len(items), "secret_fields:", bad, "enabled:", item[0].get("enabled") if item else None)'

echo "== /check персональным токеном без user (ожидаем 200, user=${U})"
curl -s -X POST "${BASE}/check" -H "${AUTH_T}" -H 'Content-Type: application/json' \
  -d '{"filename":"Модуль.bsl","text":"Процедура Тест()\nКонецПроцедуры\n"}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("user:", d.get("user"), "valid:", d.get("valid"))'

echo "== /check персональным токеном с чужим user (ожидаем 403)"
code -X POST "${BASE}/check" -H "${AUTH_T}" -H 'Content-Type: application/json' \
  -d '{"filename":"Модуль.bsl","text":"x","user":"other-user"}'; echo

echo "== /check персональным токеном с совпадающим user (ожидаем 200)"
code -X POST "${BASE}/check" -H "${AUTH_T}" -H 'Content-Type: application/json' \
  -d "{\"filename\":\"Модуль.bsl\",\"text\":\"x\",\"user\":\"${U}\"}"; echo

echo "== /check/file персональным токеном без user (ожидаем 200)"
printf 'Процедура Тест()\nКонецПроцедуры\n' > "${TMP}/Модуль.bsl"
code -X POST "${BASE}/check/file" -H "${AUTH_T}" -F "file=@${TMP}/Модуль.bsl"; echo

echo "== мастер-токен без user (ожидаем 422)"
code -X POST "${BASE}/check" -H "${AUTH_M}" -H 'Content-Type: application/json' \
  -d '{"filename":"Модуль.bsl","text":"x"}'; echo

echo "== персональный токен не управляет пулом (ожидаем 403)"
code "${BASE}/api/tokens" -H "${AUTH_T}"; echo

echo "== отключение токена (ожидаем enabled: False) и 401 на /check"
curl -s -X POST "${BASE}/api/tokens/${TID}/disable" -H "${AUTH_M}" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("enabled:", d.get("enabled"))'
code -X POST "${BASE}/check" -H "${AUTH_T}" -H 'Content-Type: application/json' -d '{"text":"x"}'; echo

echo "== включение токена обратно (ожидаем enabled: True) и 200 на /check"
curl -s -X POST "${BASE}/api/tokens/${TID}/enable" -H "${AUTH_M}" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("enabled:", d.get("enabled"))'
code -X POST "${BASE}/check" -H "${AUTH_T}" -H 'Content-Type: application/json' -d '{"text":"x"}'; echo

echo "== токен использован (ожидаем use_count > 0 и last_used_at)"
curl -s "${BASE}/api/tokens" -H "${AUTH_M}" | python3 -c 'import json,sys; items=json.load(sys.stdin); item=[i for i in items if i.get("id")=='"${TID}"'][0]; print("use_count:", item.get("use_count"), "last_used_at:", item.get("last_used_at"))'

echo "== удаление токена (ожидаем 200) и 401 на /check"
code -X DELETE "${BASE}/api/tokens/${TID}" -H "${AUTH_M}"; echo
code -X POST "${BASE}/check" -H "${AUTH_T}" -H 'Content-Type: application/json' -d '{"text":"x"}'; echo
