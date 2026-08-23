#!/usr/bin/env bash
# Exercises every endpoint and every rule (400/404/409) against a live API,
# then runs the ten-parallel-request race test described in Part 9 of the guide.
#
# Usage:
#   ./scripts/smoke-test.sh https://abc123.execute-api.eu-west-1.amazonaws.com/dev

set -euo pipefail

API_URL="${1:-}"
if [ -z "$API_URL" ]; then
  echo "Usage: $0 <API_URL>"
  exit 1
fi

PYTHON_BIN=python
python3 --version >/dev/null 2>&1 && PYTHON_BIN=python3
json_get() { "$PYTHON_BIN" -c "import sys,json; print(json.load(sys.stdin)$1)"; }

echo "== 1. Create an event =="
EVENT=$(curl -s -X POST "$API_URL/events" -H "Content-Type: application/json" \
  -d '{"name":"Smoke Test Event","date":"2026-05-15","venue":"Accra Digital Centre","capacity":60}')
echo "$EVENT"
EVENT_ID=$(echo "$EVENT" | json_get "['eventId']")

echo
echo "== 2. Register a participant =="
curl -s -X POST "$API_URL/events/$EVENT_ID/registrations" -H "Content-Type: application/json" \
  -d '{"fullName":"Ama Mensah","email":"ama@example.com","phone":"+233200000000"}'
echo

echo
echo "== 3. Duplicate registration -> expect 409 =="
curl -i -s -X POST "$API_URL/events/$EVENT_ID/registrations" -H "Content-Type: application/json" \
  -d '{"fullName":"Ama Mensah","email":"ama@example.com"}' | head -1

echo
echo "== 4. Oversell a 1-seat event -> expect 201 then 409 =="
SMALL=$(curl -s -X POST "$API_URL/events" -H "Content-Type: application/json" \
  -d '{"name":"Tiny Event","date":"2026-09-01","venue":"Room 1","capacity":1}' | json_get "['eventId']")
curl -s -o /dev/null -w "first:  %{http_code}\n" -X POST "$API_URL/events/$SMALL/registrations" \
  -H "Content-Type: application/json" -d '{"fullName":"First","email":"first@example.com"}'
curl -s -o /dev/null -w "second: %{http_code}\n" -X POST "$API_URL/events/$SMALL/registrations" \
  -H "Content-Type: application/json" -d '{"fullName":"Second","email":"second@example.com"}'

echo
echo "== 5. Race test: 10 parallel requests at a 2-seat event -> expect exactly two 201s =="
RACE=$(curl -s -X POST "$API_URL/events" -H "Content-Type: application/json" \
  -d '{"name":"Race Test","date":"2026-09-02","venue":"Room 2","capacity":2}' | json_get "['eventId']")
for i in $(seq 1 10); do
  curl -s -o /dev/null -w "%{http_code}\n" \
    -X POST "$API_URL/events/$RACE/registrations" \
    -H "Content-Type: application/json" \
    -d "{\"fullName\":\"P$i\",\"email\":\"p$i@example.com\"}" &
done
wait

echo
echo "== 6. Error paths =="
echo "missing fields ->"; curl -i -s -X POST "$API_URL/events" -H "Content-Type: application/json" -d '{}' | head -1
echo "bad email ->"; curl -i -s -X POST "$API_URL/events/$EVENT_ID/registrations" -H "Content-Type: application/json" -d '{"fullName":"X","email":"nope"}' | head -1
echo "unknown event ->"; curl -i -s -X POST "$API_URL/events/does-not-exist/registrations" -H "Content-Type: application/json" -d '{"fullName":"X","email":"x@example.com"}' | head -1

echo
echo "== 7. Read endpoints =="
curl -s "$API_URL/events" | head -c 300; echo
curl -s "$API_URL/events/$EVENT_ID" | head -c 300; echo
curl -s "$API_URL/events/$EVENT_ID/registrations" | head -c 300; echo

echo
echo "Smoke test complete."
