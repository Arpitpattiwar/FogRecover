import boto3
import pytest
from botocore.stub import ANY, Stubber
from fastapi.testclient import TestClient

from app.config import configured_repository
from app.disruptions import Cancel, ProblemError
from app.dynamodb import DynamoRepository, _key
from app.main import create_app
from app.repository import prepare_disruption, token_digest
from app.simulation import ORIGINAL_IDS, CreateScenario, create_snapshot

TABLE = "FogRecoverTest"
SCENARIO = "sc_test"
TOKEN = "fixture-token"


@pytest.fixture
def stubbed_repository():
    client = boto3.client(
        "dynamodb", region_name="us-east-1", aws_access_key_id="Test", aws_secret_access_key="Test",
    )
    with Stubber(client) as stubber:
        yield DynamoRepository(client, TABLE), stubber
        stubber.assert_no_pending_responses()


def expect_get(stubber, key, item=None):
    stubber.add_response(
        "get_item", {} if item is None else {"Item": item},
        {"TableName": TABLE, "Key": _key(SCENARIO, key), "ConsistentRead": True},
    )


def test_transaction_conflict_recovers_original_disruption_receipt(stubbed_repository):
    repo, stubber = stubbed_repository
    snapshot = create_snapshot(CreateScenario(passenger_count=50))
    request = Cancel(
        type="CANCEL", event_id="same-event", service_ids=ORIGINAL_IDS, expected_revision=1,
    )
    disrupted, result, event = prepare_disruption(snapshot, 1, request)
    original_state = repo._state_item(SCENARIO, 1, snapshot, token_digest(TOKEN))
    committed_state = repo._state_item(SCENARIO, 2, disrupted, token_digest(TOKEN))
    receipt = {
        **_key(SCENARIO, "EVENT#same-event"),
        "fingerprint": {"S": token_digest(request.model_dump_json())},
        "payload": {"S": result.model_dump_json()},
    }
    expect_get(stubber, "STATE", original_state)
    expect_get(stubber, "EVENT#same-event")
    stubber.add_client_error(
        "transact_write_items", service_error_code="TransactionCanceledException",
        expected_params={"TransactItems": [
            {"Put": {
                "Item": committed_state, "TableName": TABLE,
                "ConditionExpression": "revision = :expected",
                "ExpressionAttributeValues": {":expected": {"N": "1"}},
            }},
            {"Put": {"Item": receipt, "TableName": TABLE, "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Put": {"Item": ANY, "TableName": TABLE, "ConditionExpression": "attribute_not_exists(PK)"}},
        ]},
    )
    expect_get(stubber, "STATE", committed_state)
    expect_get(stubber, "EVENT#same-event", receipt)
    assert repo.disrupt(SCENARIO, TOKEN, request) == result

    expect_get(stubber, "STATE", committed_state)
    expect_get(stubber, "EVENT#same-event", receipt)
    with pytest.raises(ProblemError, match="different request"):
        repo.disrupt(SCENARIO, TOKEN, request.model_copy(update={"expected_revision": 2}))
    assert event.resulting_revision == 2


def test_dynamodb_health_reports_dependency_failure_without_leaking_details(stubbed_repository):
    repo, stubber = stubbed_repository
    stubber.add_client_error(
        "get_item", service_error_code="AccessDeniedException", service_message="private table details",
        expected_params={
            "TableName": TABLE, "Key": _key("readiness", "STATE"), "ConsistentRead": True,
        },
    )
    with TestClient(create_app(repo)) as client:
        response = client.get("/health")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "REPOSITORY_UNAVAILABLE"
        assert "private table details" not in response.text


def test_repository_mode_never_falls_back_silently(monkeypatch):
    monkeypatch.setenv("REPOSITORY_MODE", "memory")
    assert configured_repository().mode == "memory"
    monkeypatch.setenv("REPOSITORY_MODE", "unsupported")
    with pytest.raises(RuntimeError, match="REPOSITORY_MODE"):
        configured_repository()
    monkeypatch.setenv("REPOSITORY_MODE", "dynamodb")
    monkeypatch.delenv("DYNAMODB_TABLE", raising=False)
    with pytest.raises(RuntimeError, match="DYNAMODB_TABLE"):
        configured_repository()
