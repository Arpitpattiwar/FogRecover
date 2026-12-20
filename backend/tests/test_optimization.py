import itertools
import json
from random import Random

import pytest
from pydantic import ValidationError

from app.domain import Snapshot
from app.optimization import build_problem, compare, min_cost_flow, validate_plan
from app.simulation import FIXTURE, CreateScenario, create_snapshot


def test_counterexample():
    snapshot = create_snapshot(CreateScenario(preset="counterexample"))
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))["expected"]
    optimized, greedy = compare(snapshot)
    for name, result in (("optimized", optimized), ("greedy", greedy)):
        expected = fixture[name]
        assert {row.passenger_id: row.service_id for row in result.outcomes} == expected["assignments"]
        assert result.metrics.waitlist_penalty == fixture["waitlist_penalty"]
        assert result.metrics.penalized_objective_cost == expected["penalized_objective_cost"]
    assert greedy.outcomes[1].waitlist_reason == "CAPACITY_CONTENTION"


def test_no_recoverable_passengers():
    snapshot = create_snapshot(CreateScenario(passenger_count=50))
    assert snapshot == create_snapshot(CreateScenario(passenger_count=50))
    for result in compare(snapshot):
        assert result.outcomes == ()
        assert result.metrics.waitlist_penalty == 0
        assert result.metrics.mean_delay_minutes is None
        assert result.metrics.preserved_booking_count == 50


def test_no_available_service():
    data = create_snapshot(CreateScenario(preset="counterexample")).model_dump()
    for service in data["services"]:
        service["status"] = "CANCELLED"
    for result in compare(Snapshot.model_validate(data)):
        assert result.metrics.allocated_count == 0
        assert all(row.waitlist_reason == "NO_ELIGIBLE_SERVICE" for row in result.outcomes)


def test_validator_rejects_duplicate_and_forged_outcomes():
    snapshot = create_snapshot(CreateScenario(preset="counterexample"))
    problem = build_problem(snapshot)
    first, second = min_cost_flow(problem)
    with pytest.raises(ValueError, match="exactly once"):
        validate_plan(problem, (first, first))
    with pytest.raises(ValueError, match="outcome fields"):
        validate_plan(problem, (first.model_copy(update={"assignment_cost": 0}), second))
    with pytest.raises(ValueError, match="available recovery capacity"):
        validate_plan(problem, (problem.candidates["P001"][0].assign("P001"), second))


def test_duplicate_snapshot_ids_rejected():
    snapshot = create_snapshot(CreateScenario(preset="counterexample")).model_dump()
    snapshot["passengers"] += snapshot["passengers"][:1]
    with pytest.raises(ValidationError, match="Duplicate passenger ID"):
        Snapshot.model_validate(snapshot)


@pytest.mark.parametrize("seed", range(12))
def test_min_cost_flow_matches_exhaustive_search(seed):
    data = create_snapshot(CreateScenario(
        preset="standard", seed=seed, passenger_count=5,
    )).model_dump()
    random = Random(seed)
    for passenger in data["passengers"]:
        passenger.update(status="AFFECTED", active_service_id=None, assignment_reference_arrival=None)
    for service in data["services"]:
        if service["kind"] == "RECOVERY":
            service["seat_capacity"] = random.randrange(3)
    problem = build_problem(Snapshot.model_validate(data))
    choices = [
        (problem.waitlist(pid), *(edge.assign(pid) for edge in edges))
        for pid, edges in problem.candidates.items()
    ]

    def objective(outcomes):
        return (
            sum(row.outcome == "WAITLISTED" for row in outcomes),
            sum(row.assignment_cost or 0 for row in outcomes),
        )

    def valid_choices():
        for outcomes in itertools.product(*choices):
            try:
                validate_plan(problem, outcomes)
            except ValueError:
                continue
            yield outcomes

    optimized = min_cost_flow(problem)
    validate_plan(problem, optimized)
    assert objective(optimized) == min(map(objective, valid_choices()))
