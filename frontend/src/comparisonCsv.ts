import type { Metrics, Plan, Scenario } from "./api";

const metricColumns = [
  "affected_count", "allocated_count", "waitlisted_count", "allocation_rate",
  "total_delay_minutes", "mean_delay_minutes", "total_additional_fare_rupees",
  "total_assignment_cost", "waitlist_penalty", "penalized_objective_cost",
  "preference_matches", "preference_mismatches", "preference_any_count",
  "capacity_violations", "hard_constraint_violations", "execution_ms",
  "eligible_edge_count", "preserved_booking_count",
] as const satisfies readonly (keyof Omit<Metrics, "service_usage">)[];

function csvCell(value: string | number | null): string {
  const text = String(value ?? "");
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

export function downloadComparisonCsv(plan: Plan, scenario: Scenario) {
  const policy = plan.cost_policy;
  const planStatus = plan.status === "PROPOSED" && plan.base_revision !== scenario.revision
    ? "STALE_PROPOSAL" : plan.status;
  const header = [
    "data_mode", "preset", "seed", "snapshot_revision", "plan_id", "plan_status",
    "delay_weight", "fare_weight", "preference_penalty", "solver", ...metricColumns,
  ];
  const rows = (["optimized", "greedy"] as const).map((solver) => [
    scenario.data_mode, scenario.preset, scenario.seed, plan.base_revision, plan.plan_id, planStatus,
    policy.delay_weight, policy.fare_weight, policy.preference_penalty, solver,
    ...metricColumns.map((column) => plan[solver].metrics[column]),
  ]);
  const csv = [header, ...rows].map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `fogrecover-seed-${scenario.seed}-r${plan.base_revision}.csv`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
