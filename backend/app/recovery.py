from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime

from app.domain import CostPolicy, Model, Revision, Snapshot
from app.disruptions import ProblemError
from app.explanation import MoveStep
from app.optimization import Result, build_problem, compute_metrics


class Plan(Model):
    scenario_id: str
    plan_id: str
    base_revision: Revision
    status: Literal["PROPOSED", "APPROVED"] = "PROPOSED"
    created_at: AwareDatetime
    approved_at: AwareDatetime | None = None
    approved_revision: Revision | None = None
    inventory_version: Literal[1, 2] = 1
    cost_policy: CostPolicy
    optimized: Result
    greedy: Result


class PlanComparison(Plan):
    seating_chain: tuple[MoveStep, ...]


class PlanView(PlanComparison):
    is_stale: bool


class Approval(Model):
    plan_id: str
    status: Literal["APPROVED"] = "APPROVED"
    approved_revision: Revision
    allocated_count: int
    waitlisted_count: int


def approve_snapshot(snapshot: Snapshot, plan: Plan) -> Snapshot:
    if not plan.optimized.outcomes:
        raise ProblemError(422, "EMPTY_PLAN", "There are no passengers to approve")
    try:
        if plan.cost_policy != snapshot.cost_policy:
            raise ValueError("Plan uses a different cost policy")
        problem = build_problem(snapshot, legacy_inventory=plan.inventory_version == 1)
        for result in (plan.optimized, plan.greedy):
            if compute_metrics(problem, result.outcomes, result.metrics.execution_ms) != result.metrics:
                raise ValueError("Plan metrics do not match its outcomes")
    except ValueError as error:
        raise ProblemError(500, "INTERNAL_ERROR", "The stored plan failed validation") from error

    outcomes = {row.passenger_id: row for row in plan.optimized.outcomes}
    arrivals = {service.service_id: service.arrival_time for service in snapshot.services}
    passengers = []
    for passenger in snapshot.passengers:
        outcome = outcomes.get(passenger.passenger_id)
        if outcome is not None:
            service_id = outcome.service_id
            passenger = passenger.model_copy(update={
                "status": "WAITLISTED" if service_id is None else "REALLOCATED",
                "active_service_id": service_id, "assignment_reference_arrival": arrivals.get(service_id),
            })
        passengers.append(passenger)
    return Snapshot.model_validate(snapshot.model_copy(update={"passengers": tuple(passengers)}))


class AuditEvent(Model):
    event_id: str
    type: Literal["CANCEL", "DELAY", "CAPACITY_CHANGE", "APPROVAL"]
    service_ids: tuple[str, ...]
    created_at: datetime
    resulting_revision: Revision
    affected_passenger_ids: tuple[str, ...]
    details: dict[str, int | str]


class DisruptionResult(Model):
    event_id: str
    resulting_revision: Revision
    invalidated_count: int
    affected_passenger_ids: tuple[str, ...]
    status: Literal["APPLIED"] = "APPLIED"
