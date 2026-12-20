import json
import logging
import secrets
from time import sleep

from botocore.exceptions import BotoCoreError, ClientError

from app.disruptions import Disruption, ProblemError
from app.domain import Snapshot
from app.recovery import Approval, AuditEvent, DisruptionResult, Plan
from app.repository import (
    approval_receipt, authorize, disruption_receipt, new_id, prepare_approval,
    prepare_disruption, token_digest,
)

logger = logging.getLogger(__name__)
CREATE_ONLY = "attribute_not_exists(PK)"
MAX_ITEM_BYTES = 300 * 1024


def _unavailable(error: Exception | None = None) -> ProblemError:
    if error is not None:
        code = error.response["Error"]["Code"] if isinstance(error, ClientError) else type(error).__name__
        logger.warning("DynamoDB request failed (%s)", code)
    return ProblemError(503, "REPOSITORY_UNAVAILABLE", "Scenario storage is unavailable. Try again shortly.")


def _key(scenario_id: str, sort_key: str) -> dict:
    return {"PK": {"S": f"SCENARIO#{scenario_id}"}, "SK": {"S": sort_key}}


def _audit_key(revision: int) -> str:
    return f"AUDIT#{revision:020d}"


class DynamoRepository:
    mode = "dynamodb"

    def __init__(self, client, table: str):
        self._client = client
        self._table = table

    def _call(self, operation: str, **kwargs):
        try:
            return getattr(self._client, operation)(**kwargs)
        except (BotoCoreError, ClientError) as error:
            raise _unavailable(error) from error

    def _get(self, scenario_id: str, key: str) -> dict | None:
        return self._call(
            "get_item", TableName=self._table, Key=_key(scenario_id, key), ConsistentRead=True,
        ).get("Item")

    def check_ready(self) -> None:
        self._get("readiness", "STATE")

    def _put(self, item: dict, condition: str = CREATE_ONLY, **kwargs) -> dict:
        if len(json.dumps(item, ensure_ascii=False).encode("utf-8")) > MAX_ITEM_BYTES:
            raise ProblemError(422, "ITEM_TOO_LARGE", "The scenario exceeds the storage size limit.")
        return {"TableName": self._table, "Item": item, "ConditionExpression": condition, **kwargs}

    @staticmethod
    def _state_item(scenario_id: str, revision: int, snapshot: Snapshot, token_hash: str) -> dict:
        return {
            **_key(scenario_id, "STATE"), "revision": {"N": str(revision)},
            "token_hash": {"S": token_hash}, "payload": {"S": snapshot.model_dump_json()},
        }

    @staticmethod
    def _plan_item(scenario_id: str, plan: Plan) -> dict:
        return {
            **_key(scenario_id, f"PLAN#{plan.plan_id}"), "status": {"S": plan.status},
            "payload": {"S": plan.model_dump_json()},
        }

    def _state_update(self, scenario_id: str, state: dict, snapshot: Snapshot, revision: int) -> dict:
        return self._put(
            self._state_item(scenario_id, revision + 1, snapshot, state["token_hash"]["S"]),
            "revision = :expected", ExpressionAttributeValues={":expected": {"N": str(revision)}},
        )

    def _audit_put(self, scenario_id: str, event: AuditEvent) -> dict:
        return self._put({
            **_key(scenario_id, _audit_key(event.resulting_revision)),
            "payload": {"S": event.model_dump_json()},
        })

    def _transact(self, *puts: dict) -> bool:
        try:
            self._client.transact_write_items(TransactItems=[{"Put": item} for item in puts])
        except ClientError as error:
            if error.response["Error"]["Code"] == "TransactionCanceledException":
                reasons = {reason.get("Code") for reason in error.response.get("CancellationReasons", [])}
                if reasons <= {None, "None", "ConditionalCheckFailed", "TransactionConflict"}:
                    return False
            raise _unavailable(error) from error
        except BotoCoreError as error:
            raise _unavailable(error) from error
        return True

    def _authorize(self, scenario_id: str, token: str | None) -> dict:
        if not token:
            authorize(token, None)
        state = self._get(scenario_id, "STATE")
        authorize(token, state["token_hash"]["S"] if state else None)
        assert state is not None
        return state

    def create(self, snapshot: Snapshot) -> tuple[str, str]:
        scenario_id = new_id("sc_")
        token = secrets.token_urlsafe(32)
        self._call("put_item", **self._put(self._state_item(scenario_id, 1, snapshot, token_digest(token))))
        return scenario_id, token

    def read(self, scenario_id: str, token: str | None) -> tuple[int, Snapshot]:
        item = self._authorize(scenario_id, token)
        return int(item["revision"]["N"]), Snapshot.model_validate_json(item["payload"]["S"])

    def save_plan(self, scenario_id: str, token: str | None, plan: Plan) -> None:
        self._authorize(scenario_id, token)
        self._call("put_item", **self._put(self._plan_item(scenario_id, plan)))

    def _plan(self, scenario_id: str, plan_id: str) -> Plan:
        item = self._get(scenario_id, f"PLAN#{plan_id}")
        if item is None:
            raise ProblemError(404, "PLAN_NOT_FOUND", "Recovery plan was not found")
        return Plan.model_validate_json(item["payload"]["S"])

    def read_plan(self, scenario_id: str, token: str | None, plan_id: str) -> tuple[int, Plan]:
        state = self._authorize(scenario_id, token)
        return int(state["revision"]["N"]), self._plan(scenario_id, plan_id)

    def disrupt(self, scenario_id: str, token: str | None, request: Disruption) -> DisruptionResult:
        fingerprint = token_digest(request.model_dump_json())
        event_key = f"EVENT#{request.event_id}"
        for attempt in range(4):
            state = self._authorize(scenario_id, token)
            if previous := self._get(scenario_id, event_key):
                return disruption_receipt(
                    previous["fingerprint"]["S"], fingerprint,
                    DisruptionResult.model_validate_json(previous["payload"]["S"]),
                )
            revision = int(state["revision"]["N"])
            snapshot = Snapshot.model_validate_json(state["payload"]["S"])
            updated, result, event = prepare_disruption(snapshot, revision, request)
            if attempt == 3:
                break
            if self._transact(
                self._state_update(scenario_id, state, updated, revision),
                self._put({
                    **_key(scenario_id, event_key), "fingerprint": {"S": fingerprint},
                    "payload": {"S": result.model_dump_json()},
                }),
                self._audit_put(scenario_id, event),
            ):
                return result
            sleep(0.02 * (attempt + 1))
        raise _unavailable()

    def approve(self, scenario_id: str, token: str | None, plan_id: str) -> Approval:
        for attempt in range(4):
            state = self._authorize(scenario_id, token)
            plan = self._plan(scenario_id, plan_id)
            if receipt := approval_receipt(plan):
                return receipt
            revision = int(state["revision"]["N"])
            snapshot = Snapshot.model_validate_json(state["payload"]["S"])
            updated, approved, result, event = prepare_approval(snapshot, revision, plan)
            if attempt == 3:
                break
            if self._transact(
                self._state_update(scenario_id, state, updated, revision),
                self._put(
                    self._plan_item(scenario_id, approved), "#status = :proposed",
                    ExpressionAttributeNames={"#status": "status"},
                    ExpressionAttributeValues={":proposed": {"S": "PROPOSED"}},
                ),
                self._audit_put(scenario_id, event),
            ):
                return result
            sleep(0.02 * (attempt + 1))
        raise _unavailable()

    def events(self, scenario_id: str, token: str | None, after: int, limit: int) -> tuple[AuditEvent, ...]:
        self._authorize(scenario_id, token)
        values = {
            ":pk": _key(scenario_id, "STATE")["PK"],
            ":start": {"S": _audit_key(after + 1)}, ":end": {"S": "AUDIT#~"},
        }
        records = []
        start = {}
        while len(records) < limit:
            response = self._call(
                "query", TableName=self._table, ConsistentRead=True,
                KeyConditionExpression="PK = :pk AND SK BETWEEN :start AND :end",
                ExpressionAttributeValues=values, Limit=limit - len(records), **start,
            )
            records.extend(AuditEvent.model_validate_json(item["payload"]["S"]) for item in response["Items"])
            if not (next_key := response.get("LastEvaluatedKey")):
                break
            start = {"ExclusiveStartKey": next_key}
        return tuple(records)
