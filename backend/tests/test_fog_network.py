from collections import Counter

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.simulation import CreateScenario, create_snapshot


@pytest.mark.parametrize("count", [1, 2, 50, 100, 300])
def test_fog_network_is_seeded_and_bounded(count):
    request = CreateScenario(preset="fog_network", passenger_count=count)
    snapshot = create_snapshot(request)
    assert snapshot == create_snapshot(request)
    assert len(snapshot.passengers) == count
    assert len(snapshot.services) == 18
    assert {service.destination for service in snapshot.services} == {"Jaipur", "Agra", "Chandigarh"}
    assert len({service.service_id for service in snapshot.services}) == 18
    assert len({passenger.passenger_id for passenger in snapshot.passengers}) == count
    occupied = Counter(passenger.active_service_id for passenger in snapshot.passengers)
    assert all(occupied[service.service_id] == service.seat_capacity for service in snapshot.services
               if service.kind == "ORIGINAL")


def test_fog_network_routes_do_not_share_seats_and_preserve_other_corridors():
    with TestClient(create_app()) as client:
        created = client.post("/api/scenarios", json={
            "preset": "fog_network", "seed": 42, "passenger_count": 300,
        }).raise_for_status().json()
        url = f"/api/scenarios/{created['scenario_id']}"
        client.headers["X-Scenario-Token"] = created["scenario_token"]
        initial = created["scenario"]
        passengers = {row["passenger_id"]: row for row in initial["passengers"]}
        services = {row["service_id"]: row for row in initial["services"]}

        def post(suffix, body):
            return client.post(url + suffix, json=body).raise_for_status().json()

        event = post("/disruptions", {
            "type": "CANCEL", "event_id": "fog-wave", "expected_revision": 1,
            "service_ids": ["JAI-TR101", "JAI-TR102", "AGR-TR101", "AGR-TR102"],
        })
        assert event["invalidated_count"] == 200
        plan = post("/optimize", {"expected_revision": 2})
        for solver in ("optimized", "greedy"):
            for row in plan[solver]["outcomes"]:
                passenger = passengers[row["passenger_id"]]
                assert passenger["destination"] in ("Jaipur", "Agra")
                if row["service_id"]:
                    assert services[row["service_id"]]["destination"] == passenger["destination"]
        approved = post(f"/plans/{plan['plan_id']}/approve", {})
        assert approved["allocated_count"] == 178
        booked = client.get(url).raise_for_status().json()
        assert all(row == passengers[row["passenger_id"]] for row in booked["passengers"]
                   if row["destination"] == "Chandigarh")

        relief = post("/disruptions", {
            "type": "CAPACITY_CHANGE", "event_id": "jaipur-relief", "expected_revision": 3,
            "service_id": "JAI-TR103", "new_capacity": 48,
        })
        assert relief["invalidated_count"] == 0
        revised = post("/optimize", {"expected_revision": 4})
        assert revised["optimized"]["metrics"]["allocated_count"] == 11
        assert revised["optimized"]["metrics"]["preserved_booking_count"] == 278
        assert all(row["service_id"] in (None, "JAI-TR103") for row in revised["optimized"]["outcomes"])
        post(f"/plans/{revised['plan_id']}/approve", {})
        final = client.get(url).raise_for_status().json()
        assert final["summary"]["reallocated_count"] == 189
        assert final["summary"]["waitlisted_count"] == 11
        assert all(row == passengers[row["passenger_id"]] for row in final["passengers"]
                   if row["destination"] == "Chandigarh")
