"""Unit tests. moto creates a fake DynamoDB in memory, so these run
offline, cost nothing, and never touch your real AWS account.
"""

import json
import os
import sys

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

EVENTS_TABLE = "test-events"
REGISTRATIONS_TABLE = "test-registrations"


@pytest.fixture
def handlers(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("EVENTS_TABLE", EVENTS_TABLE)
    monkeypatch.setenv("REGISTRATIONS_TABLE", REGISTRATIONS_TABLE)
    monkeypatch.setenv("SNS_TOPIC_ARN", "")

    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="eu-west-1")
        ddb.create_table(
            TableName=EVENTS_TABLE,
            KeySchema=[{"AttributeName": "eventId", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "eventId", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        ddb.create_table(
            TableName=REGISTRATIONS_TABLE,
            KeySchema=[
                {"AttributeName": "eventId", "KeyType": "HASH"},
                {"AttributeName": "email", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "eventId", "AttributeType": "S"},
                {"AttributeName": "email", "AttributeType": "S"},
                {"AttributeName": "ticketId", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "ticketId-index",
                    "KeySchema": [{"AttributeName": "ticketId", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )

        # Import only after the fake AWS is running.
        for module in ("handlers", "utils"):
            sys.modules.pop(module, None)
        import handlers as module

        yield module


def _make_event(body=None, path=None):
    return {"body": json.dumps(body) if body else None, "pathParameters": path or {}}


def _create_sample_event(handlers, capacity=2):
    res = handlers.create_event(
        _make_event({"name": "AWS Workshop Accra", "date": "2026-05-15",
                      "venue": "Accra Digital Centre", "capacity": capacity}),
        None,
    )
    return json.loads(res["body"])["eventId"]


def test_create_event_returns_201(handlers):
    res = handlers.create_event(
        _make_event({"name": "Cloud Summit", "date": "2026-06-28",
                      "venue": "Kempinski", "capacity": 100}),
        None,
    )
    assert res["statusCode"] == 201
    body = json.loads(res["body"])
    assert body["registeredCount"] == 0
    assert body["availability"] == "Available"


def test_create_event_rejects_missing_fields(handlers):
    res = handlers.create_event(_make_event({"name": "Nameless"}), None)
    assert res["statusCode"] == 400


def test_register_issues_a_ticket(handlers):
    event_id = _create_sample_event(handlers)
    res = handlers.register(
        _make_event({"fullName": "Ama Mensah", "email": "ama@example.com"},
                     {"eventId": event_id}),
        None,
    )
    assert res["statusCode"] == 201
    assert json.loads(res["body"])["ticketId"].startswith("TKT-")


def test_register_rejects_bad_email(handlers):
    event_id = _create_sample_event(handlers)
    res = handlers.register(
        _make_event({"fullName": "Kofi", "email": "not-an-email"}, {"eventId": event_id}),
        None,
    )
    assert res["statusCode"] == 400


def test_register_blocks_duplicate_email(handlers):
    event_id = _create_sample_event(handlers)
    payload = _make_event({"fullName": "Ama", "email": "ama@example.com"},
                           {"eventId": event_id})
    handlers.register(payload, None)
    res = handlers.register(payload, None)
    assert res["statusCode"] == 409


def test_register_blocks_when_event_is_full(handlers):
    event_id = _create_sample_event(handlers, capacity=1)
    handlers.register(
        _make_event({"fullName": "A", "email": "a@example.com"}, {"eventId": event_id}), None)
    res = handlers.register(
        _make_event({"fullName": "B", "email": "b@example.com"}, {"eventId": event_id}), None)
    assert res["statusCode"] == 409


def test_get_ticket_validates(handlers):
    event_id = _create_sample_event(handlers)
    created = json.loads(handlers.register(
        _make_event({"fullName": "Ama", "email": "ama@example.com"},
                     {"eventId": event_id}), None)["body"])
    res = handlers.get_ticket(_make_event(path={"ticketId": created["ticketId"]}), None)
    assert res["statusCode"] == 200
    assert json.loads(res["body"])["valid"] is True


def test_get_ticket_rejects_unknown(handlers):
    res = handlers.get_ticket(_make_event(path={"ticketId": "TKT-000000"}), None)
    assert res["statusCode"] == 404
