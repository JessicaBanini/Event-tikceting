"""Small helpers shared by every Lambda handler.

Keeping these in one file means the response format, the JSON encoding and
the validation rules are identical across every endpoint.
"""

import json
import re
from decimal import Decimal

# DynamoDB gives numbers back as Decimal. json.dumps() does not know how to
# turn a Decimal into JSON, so we teach it.
class DecimalEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, Decimal):
            return int(obj) if obj % 1 == 0 else float(obj)
        return super().default(obj)


# The headers every response needs. Access-Control-Allow-Origin is what lets
# a browser page (our front-end) call this API.
CORS_HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
}


def response(status_code, body):
    """Build the dict shape API Gateway expects back from a Lambda."""
    return {
        "statusCode": status_code,
        "headers": CORS_HEADERS,
        "body": json.dumps(body, cls=DecimalEncoder),
    }


def parse_body(event):
    """Return the request body as a dict, or None if it is not valid JSON."""
    try:
        return json.loads(event.get("body") or "{}")
    except (json.JSONDecodeError, TypeError):
        return None


def path_param(event, name):
    """Safely read a value out of the URL path, e.g. /events/{eventId}."""
    return (event.get("pathParameters") or {}).get(name)


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def is_valid_email(value):
    return bool(value) and bool(EMAIL_PATTERN.match(value.strip()))


def missing_fields(body, required):
    """Return the list of required keys that are absent or blank."""
    return [field for field in required if not str(body.get(field, "")).strip()]
