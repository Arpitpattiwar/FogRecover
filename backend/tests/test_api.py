from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app.main import create_app
from app.simulation import ORIGINAL_IDS


def start(client, **request):
    response = client.post("/api/scenarios", json=request)
    assert response.status_code == 201, response.text
    data = response.json()
    token = {"X-Scenario-Token": data["scenario_token"]}
    return f"/api/scenarios/{data['scenario_id']}", token, data["scenario"]


def propose(client, url, token, revision):
    response = client.post(
        f"{url}/optimize", headers=token, json={"expected_revision": revision},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_disrupt_approve_and_replan():
    with TestClient(create_app()) as client:
        url, token, initial = start(client, passenger_count=300)
        assert initial["summary"]["original_count"] == 300
        assert initial["summary"]["available_recovery_seats"] == 270
        request = {
            "event_id": "cancel-originals", "type": "CANCEL",
            "service_ids": list(ORIGINAL_IDS), "expected_revision": 1,
        }
        response = client.post(f"{url}/disruptions", headers=token, json=request)
        assert response.status_code == 200, response.text
        assert response.json()["invalidated_count"] == 300
        disrupted = client.get(url, headers=token).json()
        plan = propose(client, url, token, 2)
        assert 0 < plan["optimized"]["metrics"]["allocated_count"] <= 270
        assert client.get(url, headers=token).json() == disrupted
        plan_url = f"{url}/plans/{plan['plan_id']}"
        approved = client.post(f"{plan_url}/approve", headers=token, json={})
        assert approved.status_code == 200, approved.text
        approved_state = client.get(url, headers=token).json()
        chosen = next(p["active_service_id"] for p in approved_state["passengers"] if p["active_service_id"])
        kept = {
            p["passenger_id"]: p for p in approved_state["passengers"]
            if p["active_service_id"] and p["active_service_id"] != chosen
        }
        assert kept

        invalid_capacity = client.post(f"{url}/disruptions", headers=token, json={
            "event_id": "too-low", "type": "CAPACITY_CHANGE", "service_id": chosen,
            "new_capacity": 0, "expected_revision": 3,
        })
        assert invalid_capacity.json()["error"]["code"] == "CAPACITY_BELOW_RESERVED"
        assert client.get(url, headers=token).json() == approved_state
        second = client.post(f"{url}/disruptions", headers=token, json={
            "event_id": "cancel-recovery", "type": "CANCEL", "service_ids": [chosen],
            "expected_revision": 3,
        })
        assert second.status_code == 200, second.text
        current = client.get(url, headers=token).json()
        new_plan = propose(client, url, token, 4)
        reconsidered = {row["passenger_id"] for row in new_plan["optimized"]["outcomes"]}
        assert reconsidered == {
            p["passenger_id"] for p in current["passengers"] if p["status"] in ("WAITLISTED", "AFFECTED")
        }
        assert new_plan["optimized"]["metrics"]["preserved_booking_count"] == len(kept)
        assert kept == {p["passenger_id"]: p for p in current["passengers"] if p["passenger_id"] in kept}
        assert client.post(f"{plan_url}/approve", headers=token, json={}).json() == approved.json()
        assert client.post(f"{url}/disruptions", headers=token, json=request).json() == response.json()
        conflict = client.post(f"{url}/disruptions", headers=token, json=request | {"expected_revision": 4})
        assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        events = client.get(f"{url}/events", headers=token, params={"limit": 2}).json()
        assert [event["resulting_revision"] for event in events["events"]] == [2, 3]
        next_page = client.get(f"{url}/events", headers=token, params={"cursor": events["next_cursor"]})
        assert [event["resulting_revision"] for event in next_page.json()["events"]] == [4]


def test_two_competing_approvals_and_ownership():
    with TestClient(create_app()) as client:
        url, token, _ = start(client, preset="counterexample")
        _, other_token, _ = start(client, preset="counterexample")
        assert client.get(url, headers=other_token).status_code == 401
        assert client.get(url).status_code == 401
        plans = [propose(client, url, token, 1) for _ in range(2)]
        approval_routes = [f"{url}/plans/{plan['plan_id']}/approve" for plan in plans]

        def approve(route):
            return client.post(route, headers=token, json={})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(approve, approval_routes))
        assert sorted(response.status_code for response in responses) == [200, 409]
        failed_index = next(i for i, response in enumerate(responses) if response.status_code == 409)
        assert responses[failed_index].json()["error"]["code"] == "STALE_PLAN"
        assert client.get(approval_routes[failed_index].removesuffix("/approve"), headers=token).json()["is_stale"]
        assert client.get(url, headers=token).json()["revision"] == 2
        assert len(client.get(f"{url}/events", headers=token).json()["events"]) == 1


def test_delay_threshold_is_cumulative():
    with TestClient(create_app()) as client:
        url, token, _ = start(client, passenger_count=12)
        for revision in (1, 2):
            response = client.post(f"{url}/disruptions", headers=token, json={
                "event_id": f"delay-{revision}", "type": "DELAY", "service_id": ORIGINAL_IDS[0],
                "delay_minutes": 30, "expected_revision": revision,
            })
            assert response.status_code == 200, response.text
            assert response.json()["invalidated_count"] == (0 if revision == 1 else 6)


def test_empty_plan_and_benchmark_leave_state_unchanged():
    with TestClient(create_app()) as client:
        url, token, initial = start(client, passenger_count=50)
        assert client.get("/health").json() == {"status": "ok", "repository_mode": "memory"}
        assert "/api/scenarios" in client.get("/openapi.json").json()["paths"]
        response = client.post(f"{url}/benchmark", headers=token, json={"expected_revision": 1})
        assert response.status_code == 200, response.text
        assert response.json()["optimized"]["affected_count"] == 0
        plan = propose(client, url, token, 1)
        response = client.post(f"{url}/plans/{plan['plan_id']}/approve", headers=token, json={})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "EMPTY_PLAN"
        assert client.get(url, headers=token).json() == initial
        assert client.get(f"{url}/events", headers=token).json()["events"] == []
