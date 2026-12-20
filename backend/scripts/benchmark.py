import argparse
import json
import platform
from pathlib import Path

import ortools

from app.disruptions import Cancel, apply_disruption
from app.optimization import compare
from app.simulation import CreateScenario, create_snapshot


def run_case(request: CreateScenario) -> dict:
    snapshot = create_snapshot(request)
    if snapshot.preset != "counterexample":
        original_ids = tuple(sorted({passenger.original_service_id for passenger in snapshot.passengers}))
        snapshot, _, _ = apply_disruption(snapshot, Cancel(
            event_id="benchmark", expected_revision=1, type="CANCEL", service_ids=original_ids,
        ))
    optimized, greedy = compare(snapshot)
    optimal = optimized.metrics
    baseline = greedy.metrics
    if (optimal.waitlisted_count, optimal.total_assignment_cost) > (
        baseline.waitlisted_count, baseline.total_assignment_cost,
    ):
        raise RuntimeError("The optimizer returned a worse objective than the baseline")
    return {
        "preset": snapshot.preset, "seed": snapshot.seed,
        "passenger_count": len(snapshot.passengers),
        "cost_policy": snapshot.cost_policy.model_dump(),
        "optimized": optimal.model_dump(mode="json"), "greedy": baseline.model_dump(mode="json"),
    }


def main():
    parser = argparse.ArgumentParser(description="Benchmark both solvers on identical simulated snapshots.")
    parser.add_argument("--seed", type=int, nargs="+", default=[7, 42, 99])
    parser.add_argument("--counts", type=int, nargs="+", default=[50, 100, 300])
    parser.add_argument("--output", type=Path, default=Path("artifacts/benchmark_results.json"))
    args = parser.parse_args()
    cases = [run_case(CreateScenario(preset="counterexample"))]
    for preset in ("standard", "fog_network"):
        for seed in args.seed:
            for count in args.counts:
                cases.append(run_case(CreateScenario(preset=preset, seed=seed, passenger_count=count)))
    report = {
        "data_mode": "SIMULATION",
        "timing_scope": "Solver and outcome construction only, excluding validation and HTTP",
        "environment": {
            "python": platform.python_version(), "ortools": ortools.__version__,
            "system": platform.system(), "machine": platform.machine(),
        },
        "cases": cases,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(cases)} cases to {args.output}")


if __name__ == "__main__":
    main()
