"""Lambda handlers for the Event Registration & Ticketing System.

Every function in this file is a separate Lambda function in template.yaml,
but they all share one code bundle, so they can import the same helpers.

Handler signature: (event, context)
  event   - what API Gateway sends us (path, query string, body, headers)
  context - runtime info from Lambda (request id, time remaining)
"""

import logging
import os
import uuid
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from utils import (
    is_valid_email,
    missing_fields,
    parse_body,
    path_param,
    response,
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Create clients OUTSIDE the handler. Lambda reuses the same container for
# many requests, so this work happens once instead of on every call.
dynamodb = boto3.resource("dynamodb")
sns = boto3.client("sns")

EVENTS_TABLE = os.environ["EVENTS_TABLE"]
REGISTRATIONS_TABLE = os.environ["REGISTRATIONS_TABLE"]
TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "")

events_table = dynamodb.Table(EVENTS_TABLE)
registrations_table = dynamodb.Table(REGISTRATIONS_TABLE)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _availability(event_item):
    """Add the derived fields the front-end needs: seatsLeft and label."""
    capacity = int(event_item.get("capacity", 0))
    registered = int(event_item.get("registeredCount", 0))
    seats_left = max(capacity - registered, 0)

    if seats_left == 0:
        label = "Sold out"
    elif seats_left <= max(1, capacity // 10):
        label = "Limited"
    else:
        label = "Available"

    event_item["seatsLeft"] = seats_left
    event_item["availability"] = label
    return event_item


# ---------------------------------------------------------------------------
# POST /events (organiser creates an event)
# ---------------------------------------------------------------------------
def create_event(event, context):
    body = parse_body(event)
    if body is None:
        return response(400, {"message": "Request body must be valid JSON."})

    missing = missing_fields(body, ["name", "date", "venue", "capacity"])
    if missing:
        return response(400, {"message": "Missing required fields.", "fields": missing})

    try:
        capacity = int(body["capacity"])
        if capacity <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return response(400, {"message": "capacity must be a whole number greater than 0."})

    item = {
        "eventId": str(uuid.uuid4()),
        "name": body["name"].strip(),
        "date": body["date"].strip(),  # ISO date, e.g. "2026-05-15"
        "venue": body["venue"].strip(),
        "capacity": capacity,
        "registeredCount": 0,
        "status": "OPEN",
        "createdAt": _now(),
    }

    events_table.put_item(Item=item)
    logger.info("Created event %s (%s)", item["eventId"], item["name"])
    return response(201, _availability(item))


# ---------------------------------------------------------------------------
# GET /events (public list for the registration page)
# ---------------------------------------------------------------------------
def list_events(event, context):
    # Scan reads the whole table. That is fine here because an events table is
    # small (tens of rows). Never Scan a table that grows without limit.
    result = events_table.scan()
    items = [_availability(i) for i in result.get("Items", [])]
    items.sort(key=lambda i: i.get("date", ""))
    return response(200, {"count": len(items), "events": items})


# ---------------------------------------------------------------------------
# GET /events/{eventId}
# ---------------------------------------------------------------------------
def get_event(event, context):
    event_id = path_param(event, "eventId")
    result = events_table.get_item(Key={"eventId": event_id})
    item = result.get("Item")
    if not item:
        return response(404, {"message": "Event not found."})
    return response(200, _availability(item))


# ---------------------------------------------------------------------------
# POST /events/{eventId}/registrations (a participant books a ticket)
# ---------------------------------------------------------------------------
def register(event, context):
    event_id = path_param(event, "eventId")
    body = parse_body(event)
    if body is None:
        return response(400, {"message": "Request body must be valid JSON."})

    missing = missing_fields(body, ["fullName", "email"])
    if missing:
        return response(400, {"message": "Missing required fields.", "fields": missing})

    email = body["email"].strip().lower()
    full_name = body["fullName"].strip()
    if not is_valid_email(email):
        return response(400, {"message": "That email address does not look valid."})

    # STEP 1 - Reserve a seat.
    # This single call is atomic: DynamoDB checks the condition and increments
    # the counter in one operation, so two people clicking at the same instant
    # can never both take the last seat.
    try:
        events_table.update_item(
            Key={"eventId": event_id},
            UpdateExpression="SET registeredCount = registeredCount + :one",
            ConditionExpression=(
                "attribute_exists(eventId) "
                "AND registeredCount < #cap "
                "AND #st = :open"
            ),
            ExpressionAttributeNames={"#cap": "capacity", "#st": "status"},
            ExpressionAttributeValues={":one": 1, ":open": "OPEN"},
        )
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            # Either the event does not exist, or it is full / closed.
            existing = events_table.get_item(Key={"eventId": event_id}).get("Item")
            if not existing:
                return response(404, {"message": "Event not found."})
            return response(409, {"message": "This event is full or closed."})
        raise

    # STEP 2 - Save the registration.
    # The condition means one email can only register once per event.
    ticket_id = "TKT-" + uuid.uuid4().hex[:8].upper()
    registration = {
        "eventId": event_id,
        "email": email,
        "fullName": full_name,
        "ticketId": ticket_id,
        "phone": str(body.get("phone", "")).strip(),
        "checkedIn": False,
        "registeredAt": _now(),
    }

    try:
        registrations_table.put_item(
            Item=registration,
            ConditionExpression="attribute_not_exists(eventId)",
        )
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            # Duplicate. Give the seat back so we do not lose it forever.
            events_table.update_item(
                Key={"eventId": event_id},
                UpdateExpression="SET registeredCount = registeredCount - :one",
                ExpressionAttributeValues={":one": 1},
            )
            return response(409, {"message": "This email is already registered for this event."})
        raise

    _send_confirmation(event_id, registration)
    logger.info("Ticket %s issued for %s", ticket_id, email)
    return response(201, registration)


def _send_confirmation(event_id, registration):
    """Publish a confirmation message. Never let this break the booking."""
    if not TOPIC_ARN:
        return
    try:
        event_item = events_table.get_item(Key={"eventId": event_id}).get("Item", {})
        message = (
            f"Hello {registration['fullName']},\n\n"
            f"Your registration is confirmed.\n\n"
            f"Event: {event_item.get('name', 'Event')}\n"
            f"Date: {event_item.get('date', '')}\n"
            f"Venue: {event_item.get('venue', '')}\n"
            f"Ticket: {registration['ticketId']}\n\n"
            f"Please show this ticket ID at the entrance.\n"
        )
        sns.publish(
            TopicArn=TOPIC_ARN,
            Subject="Your ticket is confirmed",
            Message=message,
        )
    except ClientError:
        # Log it and move on. A failed email must not fail the registration.
        logger.exception("Could not publish confirmation for %s", registration["ticketId"])


# ---------------------------------------------------------------------------
# GET /events/{eventId}/registrations (organiser view)
# ---------------------------------------------------------------------------
def list_registrations(event, context):
    event_id = path_param(event, "eventId")
    result = registrations_table.query(
        KeyConditionExpression=Key("eventId").eq(event_id)
    )
    items = result.get("Items", [])
    return response(200, {"eventId": event_id, "count": len(items), "registrations": items})


# ---------------------------------------------------------------------------
# GET /tickets/{ticketId} (gate check-in)
# ---------------------------------------------------------------------------
def get_ticket(event, context):
    ticket_id = path_param(event, "ticketId")
    result = registrations_table.query(
        IndexName="ticketId-index",
        KeyConditionExpression=Key("ticketId").eq(ticket_id),
    )
    items = result.get("Items", [])
    if not items:
        return response(404, {"message": "Ticket not found.", "valid": False})
    ticket = items[0]
    ticket["valid"] = True
    return response(200, ticket)
