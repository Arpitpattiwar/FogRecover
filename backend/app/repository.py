import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Lock
from typing import Protocol

from app.disruptions import Disruption, ProblemError, apply_disruption
from app.domain import Snapshot
from app.recovery import Approval, AuditEvent, DisruptionResult, Plan, approve_snapshot


def new_id(prefix: str) -> str:
    return prefix + secrets.token_hex(16)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def check_revision(current: int, expected: int, *, plan: bool = False) -> None:
    if current != expected:
        raise ProblemError(
            409, "STALE_PLAN" if plan else "REVISION_CONFLICT",
            "Scenario changed. Generate a fresh plan." if plan else "Scenario changed. Refresh and try again.",
            current_revision=current, expected_revision=expected,
        )


def authorize(token: str | None, stored_hash: str | None) -> None:
    if not token:
        raise ProblemError(401, "MISSING_TOKEN", "Scenario token is required")
    if stored_hash is None:
        raise ProblemError(404, "SCENARIO_NOT_FOUND", "Scenario was not found")
    if not secrets.compare_digest(stored_hash, token_digest(token)):
        raise ProblemError(401, "INVALID_TOKEN", "Scenario token is invalid")


def disruption_receipt(
    recorded_fingerprint: str, fingerprint: str, result: DisruptionResult,
) -> DisruptionResult:
    if recorded_fingerprint != fingerprint:
        raise ProblemError(409, "IDEMPOTENCY_CONFLICT", "Event ID already has a different request")
    return result


def prepare_disruption(
    snapshot: Snapshot, revision: int, request: Disruption,
) -> tuple[Snapshot, DisruptionResult, AuditEvent]:
    check_revision(revision, request.expected_revision)
    snapshot, service_ids, invalidated = apply_disruption(snapshot, request)
    result = DisruptionResult(
        event_id=request.event_id, resulting_revision=revision + 1,
        invalidated_count=len(invalidated), affected_passenger_ids=invalidated,
    )
    event = AuditEvent(
        event_id=request.event_id, type=request.type, service_ids=service_ids,
        created_at=datetime.now(UTC), resulting_revision=result.resulting_revision,
        affected_passenger_ids=invalidated,
        details={
            "invalidated_count": len(invalidated),
            **{name: getattr(request, name) for name in ("delay_minutes", "new_capacity")
               if hasattr(request, name)},
        },
    )
    return snapshot, result, event


def approval_receipt(plan: Plan) -> Approval | None:
    if plan.approved_revision is None:
        return None
    return Approval(
        plan_id=plan.plan_id, approved_revision=plan.approved_revision,
        allocated_count=plan.optimized.metrics.allocated_count,
        waitlisted_count=plan.optimized.metrics.waitlisted_count,
    )


def prepare_approval(
    snapshot: Snapshot, revision: int, plan: Plan,
) -> tuple[Snapshot, Plan, Approval, AuditEvent]:
    check_revision(revision, plan.base_revision, plan=True)
    snapshot = approve_snapshot(snapshot, plan)
    now = datetime.now(UTC)
    approval = Approval(
        plan_id=plan.plan_id, approved_revision=revision + 1,
        allocated_count=plan.optimized.metrics.allocated_count,
        waitlisted_count=plan.optimized.metrics.waitlisted_count,
    )
    approved = plan.model_copy(update={
        "status": "APPROVED", "approved_at": now, "approved_revision": approval.approved_revision,
    })
    event = AuditEvent(
        event_id=f"approve:{plan.plan_id}", type="APPROVAL", service_ids=tuple(sorted({
            row.service_id for row in plan.optimized.outcomes if row.service_id is not None
        })),
        created_at=now, resulting_revision=approval.approved_revision,
        affected_passenger_ids=tuple(row.passenger_id for row in plan.optimized.outcomes),
        details={
            "plan_id": plan.plan_id, "allocated_count": approval.allocated_count,
            "waitlisted_count": approval.waitlisted_count,
        },
    )
    return snapshot, approved, approval, event


class Repository(Protocol):
    mode: str

    def check_ready(self) -> None: ...
    def create(self, snapshot: Snapshot) -> tuple[str, str]: ...
    def read(self, scenario_id: str, token: str | None) -> tuple[int, Snapshot]: ...
    def save_plan(self, scenario_id: str, token: str | None, plan: Plan) -> None: ...
    def read_plan(self, scenario_id: str, token: str | None, plan_id: str) -> tuple[int, Plan]: ...
    def disrupt(self, scenario_id: str, token: str | None, request: Disruption) -> DisruptionResult: ...
    def approve(self, scenario_id: str, token: str | None, plan_id: str) -> Approval: ...
    def events(self, scenario_id: str, token: str | None, after: int, limit: int) -> tuple[AuditEvent, ...]: ...


@dataclass
class ScenarioRecord:
    snapshot: Snapshot
    token_hash: str
    revision: int = 1
    plans: dict[str, Plan] = field(default_factory=dict)
    events: list[AuditEvent] = field(default_factory=list)
    disruptions: dict[str, tuple[str, DisruptionResult]] = field(default_factory=dict)


class MemoryRepository:
    mode = "memory"

    def __init__(self):
        self._records: dict[str, ScenarioRecord] = {}
        self._lock = Lock()

    def check_ready(self) -> None:
        pass

    def create(self, snapshot: Snapshot) -> tuple[str, str]:
        scenario_id = new_id("sc_")
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._records[scenario_id] = ScenarioRecord(snapshot, token_digest(token))
        return scenario_id, token

    def _authorize(self, scenario_id: str, token: str | None) -> ScenarioRecord:
        record = self._records.get(scenario_id)
        authorize(token, record.token_hash if record else None)
        assert record is not None
        return record

    def read(self, scenario_id: str, token: str | None) -> tuple[int, Snapshot]:
        with self._lock:
            record = self._authorize(scenario_id, token)
            return record.revision, record.snapshot

    def save_plan(self, scenario_id: str, token: str | None, plan: Plan) -> None:
        with self._lock:
            self._authorize(scenario_id, token).plans[plan.plan_id] = plan

    @staticmethod
    def _get_plan(record: ScenarioRecord, plan_id: str) -> Plan:
        plan = record.plans.get(plan_id)
        if plan is None:
            raise ProblemError(404, "PLAN_NOT_FOUND", "Recovery plan was not found")
        return plan

    def read_plan(self, scenario_id: str, token: str | None, plan_id: str) -> tuple[int, Plan]:
        with self._lock:
            record = self._authorize(scenario_id, token)
            return record.revision, self._get_plan(record, plan_id)

    def disrupt(self, scenario_id: str, token: str | None, request: Disruption) -> DisruptionResult:
        fingerprint = token_digest(request.model_dump_json())
        with self._lock:
            record = self._authorize(scenario_id, token)
            if previous := record.disruptions.get(request.event_id):
                previous_fingerprint, result = previous
                return disruption_receipt(previous_fingerprint, fingerprint, result)
            snapshot, result, event = prepare_disruption(record.snapshot, record.revision, request)
            record.snapshot, record.revision = snapshot, result.resulting_revision
            record.disruptions[request.event_id] = fingerprint, result
            record.events.append(event)
            return result

    def approve(self, scenario_id: str, token: str | None, plan_id: str) -> Approval:
        with self._lock:
            record = self._authorize(scenario_id, token)
            plan = self._get_plan(record, plan_id)
            if receipt := approval_receipt(plan):
                return receipt
            snapshot, approved, approval, event = prepare_approval(record.snapshot, record.revision, plan)
            record.snapshot, record.revision = snapshot, approval.approved_revision
            record.plans[plan_id] = approved
            record.events.append(event)
            return approval

    def events(self, scenario_id: str, token: str | None, after: int, limit: int) -> tuple[AuditEvent, ...]:
        with self._lock:
            record = self._authorize(scenario_id, token)
            # The first event has revision two, and there is one event per subsequent revision.
            start = max(0, after - 1)
            return tuple(event.model_copy(deep=True) for event in record.events[start:start + limit])
