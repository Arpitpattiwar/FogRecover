from collections import Counter
from dataclasses import dataclass
from time import perf_counter
from types import MappingProxyType
from typing import Literal, Mapping

from ortools.graph.python.min_cost_flow import SimpleMinCostFlow

from app.domain import (
    Model, Passenger, Snapshot, active_bookings, added_delay_minutes, can_disrupt,
    meets_booking_constraints, recovery_reservations,
)


class SolverFailure(RuntimeError):
    pass


class Outcome(Model):
    passenger_id: str
    outcome: Literal["ASSIGNED", "WAITLISTED"]
    service_id: str | None = None
    delay_minutes: int | None = None
    additional_fare: int | None = None
    preference_mismatch: bool | None = None
    assignment_cost: int | None = None
    waitlist_reason: Literal["NO_ELIGIBLE_SERVICE", "CAPACITY_CONTENTION"] | None = None


class ServiceUsage(Model):
    service_id: str
    recovery_seat_capacity: int
    prior_committed_count: int
    newly_assigned_count: int
    remaining_after_plan: int
    available: bool


class Metrics(Model):
    affected_count: int
    allocated_count: int
    waitlisted_count: int
    allocation_rate: float
    total_delay_minutes: int
    mean_delay_minutes: float | None
    total_additional_fare_rupees: int
    total_assignment_cost: int
    waitlist_penalty: int
    penalized_objective_cost: int
    preference_matches: int
    preference_mismatches: int
    preference_any_count: int
    capacity_violations: Literal[0] = 0
    hard_constraint_violations: Literal[0] = 0
    execution_ms: float
    eligible_edge_count: int
    preserved_booking_count: int
    service_usage: tuple[ServiceUsage, ...]


class Result(Model):
    outcomes: tuple[Outcome, ...]
    metrics: Metrics


@dataclass(frozen=True)
class Candidate:
    service_id: str
    delay_minutes: int
    additional_fare: int
    preference_mismatch: bool
    cost: int

    def assign(self, passenger_id: str) -> Outcome:
        return Outcome(
            passenger_id=passenger_id, outcome="ASSIGNED", service_id=self.service_id,
            delay_minutes=self.delay_minutes, additional_fare=self.additional_fare,
            preference_mismatch=self.preference_mismatch, assignment_cost=self.cost,
        )


@dataclass(frozen=True)
class Problem:
    passengers: tuple[Passenger, ...]
    candidates: Mapping[str, tuple[Candidate, ...]]
    inventory: tuple[ServiceUsage, ...]
    preserved_booking_count: int
    waitlist_penalty: int

    def waitlist(self, passenger_id: str) -> Outcome:
        reason = "CAPACITY_CONTENTION" if self.candidates[passenger_id] else "NO_ELIGIBLE_SERVICE"
        return Outcome(passenger_id=passenger_id, outcome="WAITLISTED", waitlist_reason=reason)


def build_problem(snapshot: Snapshot, *, legacy_inventory: bool = False) -> Problem:
    passengers = tuple(sorted(
        (p for p in snapshot.passengers if p.status in ("AFFECTED", "WAITLISTED")),
        key=lambda p: p.passenger_id,
    ))
    services = sorted(
        (service for service in snapshot.services if not legacy_inventory or service.kind == "RECOVERY"),
        key=lambda service: service.service_id,
    )
    reserved = recovery_reservations(snapshot.passengers) if legacy_inventory else active_bookings(snapshot.passengers)
    inventory = []
    candidates: dict[str, list[Candidate]] = {p.passenger_id: [] for p in passengers}
    policy = snapshot.cost_policy
    max_cost = 0
    for service in services:
        available = can_disrupt(service, snapshot)
        committed = reserved[service.service_id]
        capacity = service.recovery_seat_capacity if legacy_inventory else service.seat_capacity
        remaining = capacity - committed if available else 0
        inventory.append(ServiceUsage(
            service_id=service.service_id, recovery_seat_capacity=capacity,
            prior_committed_count=committed, newly_assigned_count=0,
            remaining_after_plan=remaining, available=available,
        ))
        if not remaining:
            continue
        for passenger in passengers:
            if not meets_booking_constraints(passenger, service):
                continue
            delay = added_delay_minutes(passenger, service)
            fare = service.additional_fare
            mismatch = passenger.preferred_mode not in ("ANY", service.transport_mode)
            cost = policy.delay_weight * delay + policy.fare_weight * ((fare + 9) // 10)
            cost += policy.preference_penalty * mismatch
            candidates[passenger.passenger_id].append(Candidate(
                service.service_id, delay, fare, mismatch, cost,
            ))
            max_cost = max(max_cost, cost)
    # Even the highest possible sum of assignment costs is cheaper than one waitlist arc.
    penalty = len(passengers) * max_cost + 1 if passengers else 0
    return Problem(
        passengers, MappingProxyType({pid: tuple(edges) for pid, edges in candidates.items()}),
        tuple(inventory), len(snapshot.passengers) - len(passengers), penalty,
    )


def greedy(problem: Problem) -> tuple[Outcome, ...]:
    remaining = {row.service_id: row.remaining_after_plan for row in problem.inventory}
    outcomes = []
    for passenger in problem.passengers:
        pid = passenger.passenger_id
        candidate = min(
            (edge for edge in problem.candidates[pid] if remaining[edge.service_id]),
            key=lambda edge: (edge.cost, edge.service_id),
            default=None,
        )
        if candidate is None:
            outcomes.append(problem.waitlist(pid))
        else:
            remaining[candidate.service_id] -= 1
            outcomes.append(candidate.assign(pid))
    return tuple(outcomes)


def min_cost_flow(problem: Problem) -> tuple[Outcome, ...]:
    count = len(problem.passengers)
    if not count:
        return ()
    source = 0
    service_nodes = {
        row.service_id: node for node, row in enumerate(problem.inventory, start=count + 1)
    }
    waitlist = count + len(service_nodes) + 1
    sink = waitlist + 1
    # Leave headroom for both the total objective and the solver's internal cost scaling.
    if problem.waitlist_penalty * count * (sink + 2) >= 2**62:
        raise SolverFailure("Recovery costs exceed the allowed solver range")
    solver = SimpleMinCostFlow()
    decision_arcs = {}
    for node, passenger in enumerate(problem.passengers, start=1):
        pid = passenger.passenger_id
        solver.add_arc_with_capacity_and_unit_cost(source, node, 1, 0)
        for edge in problem.candidates[pid]:
            arc = solver.add_arc_with_capacity_and_unit_cost(
                node, service_nodes[edge.service_id], 1, edge.cost,
            )
            decision_arcs[arc] = (pid, edge)
        arc = solver.add_arc_with_capacity_and_unit_cost(node, waitlist, 1, problem.waitlist_penalty)
        decision_arcs[arc] = (pid, None)
    for row in problem.inventory:
        solver.add_arc_with_capacity_and_unit_cost(
            service_nodes[row.service_id], sink, row.remaining_after_plan, 0,
        )
    solver.add_arc_with_capacity_and_unit_cost(waitlist, sink, count, 0)
    solver.set_node_supply(source, count)
    solver.set_node_supply(sink, -count)
    if solver.solve() != solver.OPTIMAL:
        raise SolverFailure("The solver did not return an optimal recovery plan")
    return tuple(
        edge.assign(pid) if edge is not None else problem.waitlist(pid)
        for arc, (pid, edge) in decision_arcs.items() if solver.flow(arc)
    )


def validate_plan(problem: Problem, outcomes: tuple[Outcome, ...]) -> None:
    ids = {outcome.passenger_id for outcome in outcomes}
    if ids != problem.candidates.keys() or len(outcomes) != len(ids):
        raise ValueError("Plan must cover every recoverable passenger exactly once")
    assigned = Counter()
    for outcome in outcomes:
        pid = outcome.passenger_id
        if outcome.outcome == "WAITLISTED":
            expected = problem.waitlist(pid)
        else:
            edge = next(
                (edge for edge in problem.candidates[pid] if edge.service_id == outcome.service_id),
                None,
            )
            if edge is None:
                raise ValueError("Plan contains an ineligible assignment")
            expected = edge.assign(pid)
            assigned[edge.service_id] += 1
        if outcome != expected:
            raise ValueError("Plan outcome fields do not match the recovery snapshot")
    if any(assigned[row.service_id] > row.remaining_after_plan for row in problem.inventory):
        raise ValueError("Plan exceeds available recovery capacity")


def compute_metrics(
    problem: Problem, outcomes: tuple[Outcome, ...], execution_ms: float,
) -> Metrics:
    validate_plan(problem, outcomes)
    assigned = [row for row in outcomes if row.outcome == "ASSIGNED"]
    usage = Counter(row.service_id for row in assigned)
    delay = sum(row.delay_minutes or 0 for row in assigned)
    cost = sum(row.assignment_cost or 0 for row in assigned)
    mismatches = sum(row.preference_mismatch is True for row in assigned)
    any_ids = {p.passenger_id for p in problem.passengers if p.preferred_mode == "ANY"}
    any_count = sum(row.passenger_id in any_ids for row in assigned)
    waitlisted = len(outcomes) - len(assigned)
    return Metrics(
        affected_count=len(outcomes), allocated_count=len(assigned), waitlisted_count=waitlisted,
        allocation_rate=len(assigned) / len(outcomes) if outcomes else 0,
        total_delay_minutes=delay, mean_delay_minutes=delay / len(assigned) if assigned else None,
        total_additional_fare_rupees=sum(row.additional_fare or 0 for row in assigned),
        total_assignment_cost=cost, waitlist_penalty=problem.waitlist_penalty,
        penalized_objective_cost=cost + waitlisted * problem.waitlist_penalty,
        preference_matches=len(assigned) - any_count - mismatches,
        preference_mismatches=mismatches, preference_any_count=any_count,
        execution_ms=execution_ms,
        eligible_edge_count=sum(map(len, problem.candidates.values())),
        preserved_booking_count=problem.preserved_booking_count,
        service_usage=tuple(
            row.model_copy(update={
                "newly_assigned_count": usage[row.service_id],
                "remaining_after_plan": row.remaining_after_plan - usage[row.service_id],
            })
            for row in problem.inventory
        ),
    )


def compare(snapshot: Snapshot) -> tuple[Result, Result]:
    problem = build_problem(snapshot)
    results = []
    for solve in (min_cost_flow, greedy):
        start = perf_counter()
        outcomes = solve(problem)
        elapsed_ms = (perf_counter() - start) * 1000 if outcomes else 0.0
        results.append(Result(outcomes=outcomes, metrics=compute_metrics(problem, outcomes, elapsed_ms)))
    return results[0], results[1]
