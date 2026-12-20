import { useState } from "react";
import {
  Activity, Armchair, ArrowDown, ArrowRight, BusFront, ChartNoAxesCombined, CircleAlert,
  CloudFog, FlaskConical, GitPullRequest, History, LayoutDashboard, Plus, RadioTower,
  RefreshCw, ShieldCheck, TrainFront, UsersRound,
} from "lucide-react";
import type { AuditEvent, PassengerStatus, Scenario } from "./api";
import { presetLabels } from "./api";
import { PlanPanel } from "./PlanPanel";
import { dateTime, number, schedule } from "./presentation";
import { DisruptionForm, ScenarioForm } from "./ScenarioControls";
import { useDashboard } from "./useDashboard";

const passengerLabels: Record<PassengerStatus, string> = {
  ORIGINAL: "Original", AFFECTED: "Affected", WAITLISTED: "Waitlisted", REALLOCATED: "Reallocated",
};

export function App() {
  const dashboard = useDashboard();
  const { scenario, pending, error, notice, history } = dashboard;
  const [showNew, setShowNew] = useState(false);
  const disabled = Boolean(pending);
  const writeDisabled = disabled || dashboard.needsRefresh;
  const sidebar = scenario && !showNew ? "Disruption simulator" : scenario ? "New simulation" : "Set up a simulation";

  return (
    <div className="app-shell">
      <a href="#overview" className="skip-link">Skip to dashboard</a>
      <aside className="app-sidebar">
        <a className="brand" href="#overview" aria-label="FogRecover overview">
          <span className="brand-icon"><CloudFog size={23} strokeWidth={2.1} /></span>
          <span>FogRecover<small>OPERATIONS SIMULATOR</small></span>
        </a>
        <nav aria-label="Dashboard sections">
          <a href="#overview"><LayoutDashboard size={17} /> Overview</a>
          {scenario && <>
            <a href="#simulator"><RadioTower size={17} /> Simulator</a>
            <a href="#recovery"><GitPullRequest size={17} /> Recovery plan</a>
            <a href="#activity"><History size={17} /> Event history</a>
          </>}
        </nav>
        <div className="sidebar-simulation">
          <FlaskConical size={17} />
          <span>Simulation mode<small>Fictional bookings and services</small></span>
        </div>
      </aside>
      <div className="app-main">
        <header className="topbar">
          <div className="breadcrumb"><Activity size={16} /> Transport operations</div>
          <span className="simulation-label"><span /> Simulation data</span>
        </header>
        <main id="overview" className="workspace">
          <div className="workspace-heading">
            <div>
              <h1>Recovery dashboard</h1>
              {scenario
                ? <p className="scenario-context"><strong>{presetLabels[scenario.preset]}</strong>
                  <span>Seed {scenario.seed}</span><span>Revision {scenario.revision}</span><span>{dateTime.format(new Date(scenario.simulation_now))} IST</span></p>
                : <p>Simulate a transport disruption and coordinate passenger recovery.</p>}
            </div>
            {dashboard.canRefresh && <div className="header-actions">
              <button className="button secondary" type="button" disabled={disabled} onClick={dashboard.refresh}><RefreshCw size={16} /> Refresh</button>
              {scenario && <a className="button primary" href="#simulator" onClick={() => setShowNew(true)}><Plus size={17} /> New scenario</a>}
            </div>}
          </div>

          <div aria-live="polite" role="status" className={pending || notice ? "feedback status-feedback" : "sr-only"}>
            {pending ? `${pending}…` : typeof notice === "string" ? notice : (
              <CapacityFeedback {...notice} actionRequired={scenario && !dashboard.needsRefresh
                ? scenario.summary.action_required_count > 0 : undefined} />
            )}
          </div>
          {error && <div className="feedback error-feedback" role="alert"><CircleAlert size={18} /> <span>{error}</span></div>}
          {dashboard.needsRefresh && <div className="feedback error-feedback">Refresh the scenario before making another change.</div>}

          {scenario && <SummaryCards scenario={scenario} />}

          <div className="operation-grid">
            {scenario ? <ServiceTable scenario={scenario} /> : (
              <section className="panel start-panel">
                <div className="start-icon"><CloudFog size={40} strokeWidth={1.5} /></div>
                <h2>No scenario loaded</h2>
                <p>Create a seeded scenario to see service schedules, recovery seats, and passengers who need a replacement booking.</p>
                <a href="#simulator" className="text-button">Go to scenario setup <ArrowRight size={16} /></a>
              </section>
            )}
            <section className="panel simulator-panel" id="simulator" aria-labelledby="simulator-heading">
              <div className="panel-heading">
                <div className="heading-icon">{showNew || !scenario ? <FlaskConical size={20} /> : <RadioTower size={20} />}</div>
                <div className="heading-text"><h2 id="simulator-heading">{sidebar}</h2>
                  <p>{scenario && !showNew ? "Change the status or seats of a service" : "Choose a preset and seed"}</p></div>
              </div>
              {scenario && !showNew ? (
                <DisruptionForm key={scenario.scenario_id} scenario={scenario} disabled={writeDisabled}
                  retry={dashboard.retry} apply={dashboard.disrupt} />
              ) : (
                <>
                  <ScenarioForm active={Boolean(scenario)} disabled={disabled} create={(request) => {
                    void dashboard.create(request).then((created) => {
                      if (created) setShowNew(false);
                    });
                  }} />
                  {scenario && <div className="return-control"><button className="text-button" onClick={() => setShowNew(false)}>Back to simulator</button></div>}
                </>
              )}
            </section>
          </div>
          {scenario && <>
            <PassengerList key={scenario.scenario_id} scenario={scenario} />
            <PlanPanel plan={dashboard.plan} scenario={scenario} disabled={writeDisabled || Boolean(dashboard.retry)}
              generate={dashboard.optimize} approve={dashboard.approve} />
            <section id="activity" className="panel activity-panel" aria-labelledby="activity-heading">
              <div className="panel-heading"><div className="heading-icon"><History size={20} /></div>
                <div className="heading-text"><h2 id="activity-heading">Event history</h2><p>Disruptions and approved plans</p></div>
                <span className="section-note"><ArrowDown size={14} /> Revision order</span>
              </div>
              {history.events.length > 0 ? (
                <ol className="event-list">{history.events.map((event) => <EventRow key={event.event_id} event={event} />)}</ol>
              ) : <p className="panel-body muted">No events have been recorded.</p>}
              {history.next_cursor && <div className="panel-body"><button className="button secondary" disabled={disabled} onClick={dashboard.loadMore}>Load more events</button></div>}
            </section>
          </>}
        </main>
      </div>
    </div>
  );
}

function CapacityFeedback({ serviceId, before, after, actionRequired }: {
  serviceId: string;
  before: number;
  after: number;
  actionRequired: boolean | undefined;
}) {
  const difference = after - before;
  const seats = Math.abs(difference) === 1 ? "recovery seat" : "recovery seats";
  return (
    <div className="capacity-feedback">
      <strong>{difference === 0
        ? `${serviceId} recovery capacity stays at ${number.format(after)} seats.`
        : `${number.format(Math.abs(difference))} ${seats} ${difference > 0 ? "added to" : "removed from"} ${serviceId}.`}</strong>
      {difference !== 0 && <p>Seat capacity changed from {number.format(before)} to {number.format(after)} seats.</p>}
      {actionRequired && <>
        <p>Generate and approve a new recovery plan to update passenger bookings.</p>
        <p>Passengers may stay waitlisted if open seats do not meet their route, timing, fare or accessibility needs, or if eligible seats are assigned to other passengers.</p>
        <a className="text-button" href="#recovery">Go to recovery plan <ArrowRight size={16} /></a>
      </>}
      {actionRequired === false && <p>No passengers need recovery right now.</p>}
    </div>
  );
}

function SummaryCards({ scenario }: { scenario: Scenario }) {
  const summary = scenario.summary;
  const cards = [
    { label: "Affected", detail: "Bookings disrupted", value: summary.affected_count, icon: CircleAlert, tone: "amber" },
    { label: "Waitlisted", detail: "Awaiting a replacement", value: summary.waitlisted_count, icon: UsersRound, tone: "slate" },
    { label: "Reallocated", detail: "Approved replacements", value: summary.reallocated_count, icon: ShieldCheck, tone: "green" },
    { label: "Recovery seats", detail: "Available across services", value: summary.available_recovery_seats, icon: Armchair, tone: "indigo" },
  ];
  return (
    <section aria-label="Passenger and seat summary" className="summary-grid">
      {cards.map(({ label, detail, value, icon: Icon, tone }) => (
        <article key={label} className="summary-card" aria-label={label}>
          <div className="summary-title"><span>{label}</span><span className={`tile-icon ${tone}`}><Icon size={17} /></span></div>
          <strong>{number.format(value)}</strong><p>{detail}</p>
        </article>
      ))}
    </section>
  );
}

function ServiceTable({ scenario }: { scenario: Scenario }) {
  return (
    <section className="panel inventory-panel" aria-labelledby="inventory-heading">
      <div className="panel-heading">
        <div className="heading-icon"><TrainFront size={20} /></div>
        <div className="heading-text"><h2 id="inventory-heading">Service inventory</h2><p>{scenario.services.length} services · Times in IST</p></div>
        <span className="section-note">{scenario.summary.cancelled_services} cancelled</span>
      </div>
      <div className="table-scroll" tabIndex={0} aria-label="Service inventory table">
        <table>
          <thead><tr><th scope="col">Service</th><th scope="col">Route & schedule</th><th scope="col">Status</th><th scope="col">Booked</th><th scope="col">Open seats</th></tr></thead>
          <tbody>{scenario.services.map((service) => {
            const Icon = service.transport_mode === "TRAIN" ? TrainFront : BusFront;
            const tone = service.status === "CANCELLED" ? "danger" : service.status === "DELAYED" ? "warning" : "success";
            return (
              <tr key={service.service_id}>
                <th scope="row"><div className="service-id"><span className="vehicle-icon"><Icon size={17} aria-hidden="true" /></span>
                  <div><strong>{service.service_id}</strong><small>{service.transport_mode === "TRAIN" ? "Train" : "Bus"}</small></div>
                </div></th>
                <td><strong className="route">{service.origin} → {service.destination}</strong>
                  <small>{schedule(service.departure_time, service.arrival_time)}</small></td>
                <td><span className={`pill ${tone}`}>{service.status[0] + service.status.slice(1).toLowerCase()}</span></td>
                <td>{number.format(service.booked_count)} / {number.format(service.seat_capacity)}</td>
                <td>{service.can_disrupt ? number.format(service.open_seat_count) : <span className="muted">Unavailable</span>}</td>
              </tr>
            );
          })}</tbody>
        </table>
      </div>
    </section>
  );
}

function PassengerList({ scenario }: { scenario: Scenario }) {
  const [status, setStatus] = useState<PassengerStatus | "ALL">("ALL");
  const rows = scenario.passengers.filter((passenger) => status === "ALL" || status === passenger.status);
  return (
    <details className="panel passenger-panel">
      <summary><UsersRound size={18} /><strong>Passenger bookings</strong>
        <span>{scenario.summary.original_count} original · {scenario.summary.total_passengers} total</span></summary>
      <div className="panel-body">
        <label className="passenger-filter">Booking status
          <select value={status} onChange={(event) => setStatus(event.target.value as typeof status)}>
            <option value="ALL">All passengers</option>
            {Object.entries(passengerLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
        <div className="table-scroll passenger-scroll" tabIndex={0} aria-label="Passenger bookings table">
          <table>
            <thead><tr><th scope="col">Passenger</th><th scope="col">Status</th><th scope="col">Active service</th></tr></thead>
            <tbody>{rows.map((passenger) => <tr key={passenger.passenger_id}>
              <th scope="row">{passenger.passenger_id}</th><td>{passengerLabels[passenger.status]}</td>
              <td>{passenger.active_service_id ?? "—"}</td>
            </tr>)}
            {!rows.length && <tr><td colSpan={3}>No matching passengers.</td></tr>}</tbody>
          </table>
        </div>
      </div>
    </details>
  );
}

function EventRow({ event }: { event: AuditEvent }) {
  const titles = { CANCEL: "Service cancellation", DELAY: "Service delay", CAPACITY_CHANGE: "Capacity change", APPROVAL: "Plan approved" };
  const approval = event.type === "APPROVAL";
  return (
    <li className="event-row">
      <span className={`tile-icon ${approval ? "green" : "slate"}`}>{approval ? <ShieldCheck size={16} /> : <ChartNoAxesCombined size={16} />}</span>
      <div className="event-copy"><strong>{titles[event.type]}</strong>
        <p>{approval
          ? `${event.details.allocated_count ?? 0} reallocated · ${event.details.waitlisted_count ?? 0} waitlisted`
          : `${event.service_ids.join(", ")} · ${event.details.invalidated_count ?? 0} bookings reopened`}
          {event.details.delay_minutes !== undefined && ` · +${event.details.delay_minutes} min`}
          {event.details.new_capacity !== undefined && ` · ${event.details.new_capacity} total seats`}
        </p>
      </div>
      <div className="event-meta"><strong>Revision {event.resulting_revision}</strong>
        <time dateTime={event.created_at}>{dateTime.format(new Date(event.created_at))} IST</time></div>
    </li>
  );
}
