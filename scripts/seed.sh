#!/usr/bin/env bash
# Creates two sample events so the front-end has something to show.
#
# Usage:
#   ./scripts/seed.sh https://abc123.execute-api.eu-west-1.amazonaws.com/dev

set -euo pipefail

API_URL="${1:-}"
if [ -z "$API_URL" ]; then
  echo "Usage: $0 <API_URL>"
  exit 1
fi

echo "Seeding events into $API_URL"

curl -s -X POST "$API_URL/events" \
  -H "Content-Type: application/json" \
  -d '{
        "name": "AWS Workshop Accra 2026",
        "date": "2026-05-15",
        "venue": "Accra Digital Centre",
        "capacity": 60
      }'
echo

curl -s -X POST "$API_URL/events" \
  -H "Content-Type: application/json" \
  -d '{
        "name": "Cloud Solutions Summit",
        "date": "2026-06-28",
        "venue": "Kempinski Hotel, Accra",
        "capacity": 10
      }'
echo

echo "Done. Listing events:"
curl -s "$API_URL/events"
echo
