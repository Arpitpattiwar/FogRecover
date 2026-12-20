import argparse
from collections.abc import Callable
from time import monotonic, sleep

import httpx


def wait_until_healthy(client: httpx.Client, mode: str) -> None:
    deadline = monotonic() + 60
    while monotonic() < deadline:
        try:
            response = client.get("/health", timeout=3)
            if response.is_success and response.json() == {"status": "ok", "repository_mode": mode}:
                return
        except (httpx.RequestError, ValueError):
            pass
        sleep(1)
    raise RuntimeError(f"The {mode} backend did not become healthy after restart")


def run(
    base_url: str, expected_mode: str | None = None, restart: Callable[[], None] | None = None,
):
    with httpx.Client(base_url=base_url, timeout=10, trust_env=False) as client:
        def request(method, path, **kwargs):
            return client.request(method, path, **kwargs).raise_for_status().json()

        health = request("GET", "/health")
        assert health["status"] == "ok"
        if expected_mode:
            assert health["repository_mode"] == expected_mode
        if restart and health["repository_mode"] != "dynamodb":
            raise RuntimeError("Restart persistence requires the DynamoDB repository")
        assert "/api/scenarios" in request("GET", "/openapi.json")["paths"]
        created = request("POST", "/api/scenarios", json={"passenger_count": 300, "seed": 42})
        url = f"/api/scenarios/{created['scenario_id']}"
        client.headers["X-Scenario-Token"] = created["scenario_token"]

        def cancel(event_id, revision, service_ids):
            return request("POST", f"{url}/disruptions", json={
                "event_id": event_id, "expected_revision": revision,
                "type": "CANCEL", "service_ids": service_ids,
            })

        def propose(revision):
            return request("POST", f"{url}/optimize", json={"expected_revision": revision})

        disruption = cancel("smoke-originals", 1, ["TR101", "TR102"])
        assert disruption["invalidated_count"] == 300
        proposal = propose(2)
        approval = request("POST", f"{url}/plans/{proposal['plan_id']}/approve", json={})
        assert approval["approved_revision"] == 3
        state = request("GET", url)
        recovery = next(service for service in state["services"] if service["committed_recovery_count"])
        second = cancel("smoke-recovery", 3, [recovery["service_id"]])
        assert second["invalidated_count"] == recovery["committed_recovery_count"]
        replanned = propose(4)
        revised = replanned["optimized"]["metrics"]
        assert revised["preserved_booking_count"] == approval["allocated_count"] - second["invalidated_count"]
        assert revised["affected_count"] == second["invalidated_count"] + approval["waitlisted_count"]
        reapproval = request("POST", f"{url}/plans/{replanned['plan_id']}/approve", json={})
        assert reapproval["approved_revision"] == 5
        assert request("POST", f"{url}/plans/{proposal['plan_id']}/approve", json={}) == approval
        final_state = request("GET", url)
        final_passengers = {row["passenger_id"]: row for row in final_state["passengers"]}
        retained = [
            row for row in state["passengers"]
            if row["active_service_id"] and row["active_service_id"] != recovery["service_id"]
        ]
        assert all(final_passengers[row["passenger_id"]] == row for row in retained)
        events = request("GET", f"{url}/events")["events"]
        assert [event["resulting_revision"] for event in events] == [2, 3, 4, 5]
        print(
            f"{health['repository_mode']}: approved {approval['allocated_count']} seats, "
            f"invalidated {second['invalidated_count']}, preserved {revised['preserved_booking_count']}, "
            f"and reconsidered {revised['affected_count']} passengers.",
            flush=True,
        )
        if restart is not None:
            approved_paths = [f"{url}/plans/{plan['plan_id']}" for plan in (proposal, replanned)]
            approved_plans = [request("GET", path) for path in approved_paths]
            restart()
            wait_until_healthy(client, health["repository_mode"])
            assert request("GET", url) == final_state
            assert [request("GET", path) for path in approved_paths] == approved_plans
            assert request("GET", f"{url}/events")["events"] == events
            assert request("POST", f"{approved_paths[0]}/approve", json={}) == approval
            assert cancel("smoke-originals", 1, ["TR101", "TR102"]) == disruption
            assert request("GET", url) == final_state
            assert request("GET", f"{url}/events")["events"] == events
            print("Restart check passed: same scenario, plans, events, and original mutation receipts.")


def prompt_for_restart() -> None:
    input("On the deployment host, run 'docker compose restart backend', then press Enter here. ")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the FogRecover workflow against a running API.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--expect-mode", choices=("memory", "dynamodb"))
    parser.add_argument("--verify-restart", action="store_true", help="Pause for a DynamoDB backend restart")
    args = parser.parse_args()
    run(args.base_url, args.expect_mode, prompt_for_restart if args.verify_restart else None)
