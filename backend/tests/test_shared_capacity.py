import json
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.disruptions import Cancel
from app.domain import Snapshot
from app.main import create_app
from app.optimization import Result, build_problem, compute_metrics, greedy, min_cost_flow
from app.recovery import Plan
from app.repository import MemoryRepository
from app.simulation import ORIGINAL_IDS, CreateScenario, create_snapshot


def test_source_train_takes_replacements_into_the_same_seat_pool():
    with TestClient(create_app()) as client:
        created = client.post("/api/scenarios", json={"passenger_count": 50}).json()
        path = f"/api/scenarios/{created['scenario_id']}"
        client.headers["X-Scenario-Token"] = created["scenario_token"]

        def change(revision, **change_fields):
            response = client.post(path + "/disruptions", json={
                "expected_revision": revision, "event_id": f"event-{revision}", **change_fields,
            })
            return response

        def service(state, service_id):
            return next(row for row in state["services"] if row["service_id"] == service_id)

        first, second = ORIGINAL_IDS
        assert service(created["scenario"], second)["booked_count"] == 25
        assert change(1, type="CAPACITY_CHANGE", service_id=second, new_capacity=24).status_code == 422
        assert change(1, type="CAPACITY_CHANGE", service_id=second, new_capacity=30).status_code == 200
        assert change(2, type="CANCEL", service_ids=[first]).json()["invalidated_count"] == 25
        before = client.get(path).json()
        assert service(before, second)["open_seat_count"] == 5
        plan = client.post(path + "/optimize", json={"expected_revision": 3}).json()
        for solver in ("optimized", "greedy"):
            usage = next(row for row in plan[solver]["metrics"]["service_usage"] if row["service_id"] == second)
            assert usage["prior_committed_count"] == 25
            assert usage["newly_assigned_count"] == 5
            assert usage["remaining_after_plan"] == 0
        assert client.get(path).json() == before
        approval = client.post(path + f"/plans/{plan['plan_id']}/approve", json={})
        assert approval.status_code == 200, approval.text
        after = client.get(path).json()
        assert service(after, second)["booked_count"] == 30
        assert service(after, second)["open_seat_count"] == 0
        assert [p for p in after["passengers"] if p["status"] == "ORIGINAL"] == [
            p for p in before["passengers"] if p["status"] == "ORIGINAL"
        ]
        assert change(4, type="CAPACITY_CHANGE", service_id=second, new_capacity=29).status_code == 422
        assert change(4, type="CANCEL", service_ids=[second]).json()["invalidated_count"] == 30


def test_existing_snapshot_and_unapproved_plan_still_load_and_approve():
    repo = MemoryRepository()
    current = create_snapshot(CreateScenario(passenger_count=50)).model_dump(mode="json")
    for service in current["services"]:
        del service["seat_capacity"]
    migrated = Snapshot.model_validate_json(json.dumps(current))
    assert tuple(service.seat_capacity for service in migrated.services[:2]) == (25, 25)
    scenario_id, token = repo.create(migrated)
    repo.disrupt(scenario_id, token, Cancel(
        type="CANCEL", expected_revision=1, event_id="originals", service_ids=ORIGINAL_IDS,
    ))
    revision, snapshot = repo.read(scenario_id, token)
    problem = build_problem(snapshot, legacy_inventory=True)
    optimal, baseline = min_cost_flow(problem), greedy(problem)
    original_plan = Plan(
        scenario_id=scenario_id, plan_id="old-plan", base_revision=revision,
        created_at=datetime.now(UTC), cost_policy=snapshot.cost_policy,
        optimized=Result(outcomes=optimal, metrics=compute_metrics(problem, optimal, 0)),
        greedy=Result(outcomes=baseline, metrics=compute_metrics(problem, baseline, 0)),
    )
    saved = Plan.model_validate_json(original_plan.model_dump_json(exclude={"inventory_version"}))
    repo.save_plan(scenario_id, token, saved)
    assert repo.approve(scenario_id, token, saved.plan_id).allocated_count == 44


def test_seat_chain_explains_counterexample_without_modifying_the_plan():
    with TestClient(create_app()) as client:
        created = client.post("/api/scenarios", json={"preset": "counterexample"}).json()
        path = f"/api/scenarios/{created['scenario_id']}"
        client.headers["X-Scenario-Token"] = created["scenario_token"]
        plan = client.post(path + "/optimize", json={"expected_revision": 1}).json()
        expected = [
            {"passenger_id": "P001", "from_service_id": "A", "to_service_id": "B"},
            {"passenger_id": "P002", "from_service_id": None, "to_service_id": "A"},
        ]
        assert plan["seating_chain"] == expected
        assert client.get(path + f"/plans/{plan['plan_id']}").json()["seating_chain"] == expected
        assert client.get(path).json() == created["scenario"]
        assert client.get(path + "/events").json()["events"] == []
