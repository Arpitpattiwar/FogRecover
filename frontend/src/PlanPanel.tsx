import { lazy, Suspense, useState } from "react";
import { BarChart3, ChevronLeft, ChevronRight, ClipboardCheck, Download, GitPullRequest, ShieldCheck, Sparkles } from "lucide-react";
import type { Metrics, Plan, Scenario } from "./api";
import { downloadComparisonCsv } from "./comparisonCsv";
import { money, number } from "./presentation";

const OutcomeChart = lazy(() => import("./OutcomeChart"));

const pageSize = 12;
const waitlistReasons = {
  NO_ELIGIBLE_SERVICE: "No eligible service with seats",
  CAPACITY_CONTENTION: "Eligible seats allocated to other passengers",
};

export function PlanPanel({ plan, scenario, disabled, generate, approve }: {
  plan: Plan | null;
  scenario: Scenario;
  disabled: boolean;
  generate: () => void;
  approve: () => void;
}) {
  const stale = plan?.status === "PROPOSED" && plan.base_revision !== scenario.revision;
  const canGenerate = scenario.summary.action_required_count > 0;
  return (
    <section className="panel plan-panel" id="recovery" aria-labelledby="recovery-heading">
      <div className="panel-heading wrap-heading">
        <div className="heading-icon"><GitPullRequest size={20} /></div>
        <div className="heading-text">
          <h2 id="recovery-heading">Recovery plan</h2>
          <p>{plan ? `Seed ${scenario.seed} · Snapshot revision ${plan.base_revision}` : "Preview and compare recovery options"}</p>
        </div>
        <button className="button primary" disabled={disabled || !canGenerate} onClick={generate}>
          <Sparkles size={16} /> {plan ? "Generate new plan" : "Generate recovery plan"}
        </button>
      </div>
      {!plan ? (
        <div className="empty-inline">
          <ClipboardCheck size={25} />
          <div><strong>{canGenerate ? "Passengers ready for planning" : "No passengers need recovery"}</strong>
            <p>{canGenerate
              ? "Generate a plan to see proposed assignments and compare them with the greedy baseline."
              : "Apply a disruption to reopen passenger bookings."}</p></div>
        </div>
      ) : (
        <>
          <div className="plan-status">
            <span className={`pill ${plan.status === "APPROVED" ? "success" : stale ? "warning" : "blue"}`}>
              {plan.status === "APPROVED" ? "Approved" : stale ? "Stale proposal" : "Proposed"}
            </span>
            <span>{plan.status === "APPROVED"
              ? `Committed at revision ${plan.approved_revision}`
              : stale ? "Scenario changed. Generate a fresh plan." : "Approval commits the optimized assignments."}</span>
            <span className="preserved"><ShieldCheck size={16} /> {plan.optimized.metrics.preserved_booking_count} bookings preserved</span>
          </div>
          <OutcomeSummary plan={plan} />
          <Comparison plan={plan} scenario={scenario} />
          <PlanDetails key={plan.plan_id} plan={plan} />
          {plan.status === "PROPOSED" && (
            <div className="plan-footer">
              <button
                className="button primary"
                disabled={disabled || stale || !plan.optimized.metrics.affected_count}
                onClick={approve}
              ><ClipboardCheck size={17} /> Approve optimized plan</button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function OutcomeSummary({ plan }: { plan: Plan }) {
  const optimized = plan.optimized.metrics.allocated_count;
  const greedy = plan.greedy.metrics.allocated_count;
  const gain = optimized - greedy;
  const chain = plan.seating_chain ?? [];
  return (
    <section className="outcome-summary" aria-label="Recovery outcomes">
      <dl className="outcome-scoreboard">
        <div><dt>Optimized seats</dt><dd>{number.format(optimized)}</dd></div>
        <div><dt>Greedy seats</dt><dd>{number.format(greedy)}</dd></div>
        <div><dt>Additional passengers seated</dt><dd>{gain > 0 ? "+" : ""}{number.format(gain)}</dd></div>
      </dl>
      {chain.length > 0 && (
        <section className="seating-chain" aria-labelledby="chain-heading">
          <h3 id="chain-heading">How the optimizer seats one more</h3>
          <p>One sequence of seat changes between the greedy and optimized plans.</p>
          <ol>
            {chain.map((step) => (
              <li key={step.passenger_id}>
                <strong>{step.passenger_id}</strong> moves from {step.from_service_id ?? "the waitlist"} to {step.to_service_id}.
              </li>
            ))}
          </ol>
        </section>
      )}
      {gain === 0 && <p className="form-hint">Both plans seat the same number of passengers.</p>}
    </section>
  );
}

function Comparison({ plan, scenario }: { plan: Plan; scenario: Scenario }) {
  const { metrics: optimized } = plan.optimized;
  const { metrics: greedy } = plan.greedy;
  const rows: Array<[string, (metrics: Metrics) => string]> = [
    ["Allocated", (m) => number.format(m.allocated_count)],
    ["Waitlisted", (m) => number.format(m.waitlisted_count)],
    ["Weighted assignment cost", (m) => `${number.format(m.total_assignment_cost)} pts`],
    ["Total delay", (m) => `${number.format(m.total_delay_minutes)} min`],
    ["Mean delay", (m) => m.mean_delay_minutes === null ? "—" : `${m.mean_delay_minutes.toFixed(1)} min`],
    ["Additional fare", (m) => money.format(m.total_additional_fare_rupees)],
    ["Solve time", (m) => `${m.execution_ms.toFixed(2)} ms`],
  ];
  return (
    <div className="comparison">
      <div className="comparison-chart">
        <div className="comparison-heading">
          <h3><BarChart3 size={17} /> Passenger outcomes</h3>
          <button type="button" className="button secondary" onClick={() => downloadComparisonCsv(plan, scenario)}>
            <Download size={16} /> Export CSV
          </button>
        </div>
        <div className="chart-box" aria-hidden="true">
          <Suspense fallback={null}><OutcomeChart optimized={optimized} greedy={greedy} /></Suspense>
        </div>
        <div className="chart-legend"><span>Allocated</span><span>Waitlisted</span></div>
        <p className="form-hint">Compare allocation counts first. Delay and fare reflect the passengers each plan serves.</p>
      </div>
      <div className="table-scroll comparison-table">
        <table aria-label="Solver comparison">
          <thead><tr><th scope="col">Metric</th><th scope="col">Optimized</th><th scope="col">Greedy</th></tr></thead>
          <tbody>{rows.map(([label, format]) => (
            <tr key={label}><th scope="row">{label}</th><td>{format(optimized)}</td><td>{format(greedy)}</td></tr>
          ))}</tbody>
        </table>
      </div>
    </div>
  );
}

function PlanDetails({ plan }: { plan: Plan }) {
  const [algorithm, setAlgorithm] = useState<"optimized" | "greedy">("optimized");
  const [filter, setFilter] = useState("all");
  const [page, setPage] = useState(0);
  const result = plan[algorithm];
  const outcomes = result.outcomes.filter((row) => filter === "all" || row.outcome === filter);
  const pageCount = Math.max(1, Math.ceil(outcomes.length / pageSize));
  const policy = plan.cost_policy;
  return (
    <div className="plan-details">
      <div className="details-heading">
        <h3>Passenger assignments</h3>
        <div className="filter-row">
          <label>Algorithm<select value={algorithm} onChange={(event) => {
            setAlgorithm(event.target.value as typeof algorithm);
            setPage(0);
          }}><option value="optimized">Optimized</option><option value="greedy">Greedy</option></select></label>
          <label>Outcome<select value={filter} onChange={(event) => {
            setFilter(event.target.value);
            setPage(0);
          }}><option value="all">All outcomes</option><option value="ASSIGNED">Assigned</option><option value="WAITLISTED">Waitlisted</option></select></label>
        </div>
      </div>
      <div className="table-scroll" tabIndex={0} aria-label="Passenger assignments">
        <table>
          <thead><tr><th scope="col">Passenger</th><th scope="col">Replacement</th><th scope="col">Delay</th><th scope="col">Fare</th><th scope="col">Preference</th><th scope="col">Cost / reason</th></tr></thead>
          <tbody>
            {outcomes.slice(page * pageSize, (page + 1) * pageSize).map((row) => (
              <tr key={row.passenger_id}>
                <th scope="row">{row.passenger_id}</th>
                {row.outcome === "ASSIGNED" ? (
                  <><td>{row.service_id}</td><td>{row.delay_minutes} min</td><td>{money.format(row.additional_fare)}</td>
                    <td>{row.preference_mismatch ? "Different mode" : "No penalty"}</td><td>{row.assignment_cost} pts</td></>
                ) : (
                  <><td><span className="pill warning">Waitlisted</span></td><td>—</td><td>—</td><td>—</td><td>{waitlistReasons[row.waitlist_reason]}</td></>
                )}
              </tr>
            ))}
            {!outcomes.length && <tr><td colSpan={6}>No matching outcomes.</td></tr>}
          </tbody>
        </table>
      </div>
      {pageCount > 1 && <div className="pagination">
        <button className="button icon-button secondary" aria-label="Previous assignments page" disabled={page === 0} onClick={() => setPage(page - 1)}><ChevronLeft size={17} /></button>
        <span>Page {page + 1} of {pageCount}</span>
        <button className="button icon-button secondary" aria-label="Next assignments page" disabled={page + 1 >= pageCount} onClick={() => setPage(page + 1)}><ChevronRight size={17} /></button>
      </div>}
      <details className="usage">
        <summary>Recovery seat usage and cost policy</summary>
        <p className="form-hint">{policy.delay_weight} pts / minute of delay · {policy.fare_weight} pts / ₹10 of extra fare (rounded up) · {policy.preference_penalty} pts for a different mode</p>
        <div className="table-scroll" tabIndex={0} aria-label="Recovery seat usage">
          <table>
            <thead><tr><th scope="col">Service</th><th scope="col">Capacity</th><th scope="col">Prior bookings</th><th scope="col">New assignments</th><th scope="col">Seats left</th></tr></thead>
            <tbody>{result.metrics.service_usage.map((row) => (
              <tr key={row.service_id}><th scope="row">{row.service_id}</th>
                <td>{row.recovery_seat_capacity}</td><td>{row.prior_committed_count}</td>
                <td>{row.newly_assigned_count}</td><td>{row.available ? row.remaining_after_plan : "Unavailable"}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
