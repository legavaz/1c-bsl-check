#!/usr/bin/env bash
# Замер тёплого движка через сервис: health + 3 проверки подряд.
set -uo pipefail
TOKEN="$(cat "$(dirname "$0")/../.token")"
BASE="http://localhost:8080"

echo "== health"
curl -s "$BASE/health"; echo

for i in 1 2 3; do
  BODY='{"filename":"Замер.bsl","user":"bench","text":"Процедура Тест()\n    Массив = Новый Массив;\n    Массив.НесуществующийМетод();\n    Результат = СтрНайти();\nКонецПроцедуры\n"}'
  curl -s -X POST "$BASE/check" -H "Authorization: Bearer ${TOKEN}" \
    -H 'Content-Type: application/json' -d "$BODY" \
    | python3 -c 'import json,sys; d=json.load(sys.stdin); print("run:", d.get("duration_ms"), "ms | valid:", d.get("valid"), "| codes:", sorted({x["code"] for x in d.get("errors",[])+d.get("warnings",[])}), "| err:", d.get("detail"))'
done

echo "== health again"
curl -s "$BASE/health"; echo
