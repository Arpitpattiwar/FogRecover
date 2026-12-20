import json
import runpy
from pathlib import Path
from unittest.mock import Mock

from app.disruptions import CapacityChange, Delay
from app.dynamodb import DynamoRepository
from app.repository import prepare_disruption
from app.simulation import CreateScenario, create_snapshot

worker = runpy.run_path(str(
    Path(__file__).resolve().parents[2] / "infrastructure/operator-alerts/worker/alerts.py"
))


def audit_record(request):
    snapshot = create_snapshot(CreateScenario(passenger_count=50))
    _, _, audit = prepare_disruption(snapshot, 1, request)
    item = DynamoRepository(Mock(), "FogRecover")._audit_put("sc_test", audit)["Item"]
    return {
        "eventName": "INSERT", "eventID": "stream-event-id",
        "dynamodb": {"Keys": {"SK": item["SK"]}, "NewImage": item, "SequenceNumber": "2"},
    }


def test_reopening_delay_publishes_only_operator_summary(monkeypatch):
    client = Mock()
    client.put_events.return_value = {"FailedEntryCount": 0}
    monkeypatch.setattr("boto3.client", lambda _: client)
    monkeypatch.setenv("EVENT_BUS_NAME", "test-bus")
    record = audit_record(Delay(
        type="DELAY", event_id="delay", expected_revision=1, service_id="TR101", delay_minutes=60,
    ))
    assert worker["handler"]({"Records": [record]}, None) == {"batchItemFailures": []}
    entry, = client.put_events.call_args.kwargs["Entries"]
    assert entry["EventBusName"] == "test-bus"
    assert entry["Source"] == "fogrecover.simulation"
    assert entry["DetailType"] == "Bookings reopened"
    assert json.loads(entry["Detail"]) == {
        "alert_id": "stream-event-id", "disruption": "Delay", "services": "TR101",
        "reopened_bookings": 25, "revision": 2,
    }


def test_capacity_change_and_short_delay_do_not_publish(monkeypatch):
    client = Mock()
    monkeypatch.setattr("boto3.client", lambda _: client)
    records = [
        audit_record(CapacityChange(
            type="CAPACITY_CHANGE", event_id="capacity", expected_revision=1,
            service_id="TR103", new_capacity=30,
        )),
        audit_record(Delay(
            type="DELAY", event_id="short-delay", expected_revision=1,
            service_id="TR101", delay_minutes=10,
        )),
    ]
    assert worker["handler"]({"Records": records}, None) == {"batchItemFailures": []}
    client.put_events.assert_not_called()


def test_eventbridge_entry_failure_marks_only_the_failed_record(monkeypatch):
    client = Mock()
    client.put_events.return_value = {
        "FailedEntryCount": 1, "Entries": [{"ErrorCode": "InternalFailure"}],
    }
    monkeypatch.setattr("boto3.client", lambda _: client)
    monkeypatch.setenv("EVENT_BUS_NAME", "test-bus")
    record = audit_record(Delay(
        type="DELAY", event_id="delay", expected_revision=1, service_id="TR101", delay_minutes=60,
    ))
    assert worker["handler"]({"Records": [record]}, None) == {
        "batchItemFailures": [{"itemIdentifier": "2"}],
    }
