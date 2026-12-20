export type Preset = "standard" | "counterexample" | "fog_network";

export const presetLabels: Record<Preset, string> = {
  standard: "Delhi → Jaipur",
  counterexample: "Two-passenger counterexample",
  fog_network: "Multi-city fog · Jaipur, Agra and Chandigarh",
};
export type PassengerStatus = "ORIGINAL" | "AFFECTED" | "WAITLISTED" | "REALLOCATED";

export interface Passenger {
  passenger_id: string;
  original_service_id: string;
  status: PassengerStatus;
  active_service_id: string | null;
  assignment_reference_arrival: string | null;
}

export interface Service {
  service_id: string;
  transport_mode: "TRAIN" | "BUS";
  origin: string;
  destination: string;
  departure_time: string;
  arrival_time: string;
  status: "SCHEDULED" | "DELAYED" | "CANCELLED";
  seat_capacity: number;
  booked_count: number;
  open_seat_count: number;
  committed_recovery_count: number;
  can_disrupt: boolean;
}

export interface Scenario {
  scenario_id: string;
  revision: number;
  preset: Preset;
  seed: number;
  simulation_now: string;
  delay_trigger_minutes: number;
  data_mode: "SIMULATION";
  passengers: Passenger[];
  services: Service[];
  summary: {
    total_passengers: number;
    original_count: number;
    affected_count: number;
    waitlisted_count: number;
    reallocated_count: number;
    action_required_count: number;
    cancelled_services: number;
    available_recovery_seats: number;
  };
}

export type Outcome = {
  passenger_id: string;
} & ({
  outcome: "ASSIGNED";
  service_id: string;
  delay_minutes: number;
  additional_fare: number;
  preference_mismatch: boolean;
  assignment_cost: number;
  waitlist_reason: null;
} | {
  outcome: "WAITLISTED";
  service_id: null;
  waitlist_reason: "NO_ELIGIBLE_SERVICE" | "CAPACITY_CONTENTION";
});

export interface ServiceUsage {
  service_id: string;
  recovery_seat_capacity: number;
  prior_committed_count: number;
  newly_assigned_count: number;
  remaining_after_plan: number;
  available: boolean;
}

export interface Metrics {
  affected_count: number;
  allocated_count: number;
  waitlisted_count: number;
  allocation_rate: number;
  total_delay_minutes: number;
  mean_delay_minutes: number | null;
  total_additional_fare_rupees: number;
  total_assignment_cost: number;
  waitlist_penalty: number;
  penalized_objective_cost: number;
  preference_matches: number;
  preference_mismatches: number;
  preference_any_count: number;
  capacity_violations: number;
  hard_constraint_violations: number;
  execution_ms: number;
  eligible_edge_count: number;
  preserved_booking_count: number;
  service_usage: ServiceUsage[];
}

interface SolverResult {
  outcomes: Outcome[];
  metrics: Metrics;
}

export interface Plan {
  plan_id: string;
  base_revision: number;
  status: "PROPOSED" | "APPROVED";
  approved_revision: number | null;
  cost_policy: { delay_weight: number; fare_weight: number; preference_penalty: number };
  optimized: SolverResult;
  greedy: SolverResult;
  seating_chain?: Array<{ passenger_id: string; from_service_id: string | null; to_service_id: string }>;
}

export type DisruptionChange =
  | { type: "CANCEL"; service_ids: string[] }
  | { type: "DELAY"; service_id: string; delay_minutes: number }
  | { type: "CAPACITY_CHANGE"; service_id: string; new_capacity: number };

export type Disruption = DisruptionChange & { event_id: string; expected_revision: number };

export interface AuditEvent {
  event_id: string;
  type: Disruption["type"] | "APPROVAL";
  service_ids: string[];
  created_at: string;
  resulting_revision: number;
  details: {
    invalidated_count?: number;
    allocated_count?: number;
    waitlisted_count?: number;
    delay_minutes?: number;
    new_capacity?: number;
  };
}

export interface EventPage {
  events: AuditEvent[];
  next_cursor: string | null;
}

export interface Session {
  scenario_id: string;
  scenario_token: string;
}

export interface CreateRequest {
  preset: Preset;
  passenger_count: number;
  seed: number;
  delay_trigger_minutes: number;
}

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
  }
}

async function request<T>(path: string, session?: Session, body?: unknown): Promise<T> {
  const headers = new Headers({ Accept: "application/json" });
  if (session) headers.set("X-Scenario-Token", session.scenario_token);
  if (body !== undefined) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(path, {
      method: body === undefined ? "GET" : "POST",
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "NETWORK", "Could not reach FogRecover. Check the connection and retry.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || data === null) {
    throw new ApiError(
      response.ok ? 502 : response.status,
      data?.error?.code ?? "API_ERROR",
      data?.error?.message ?? "The FogRecover API is unavailable. Check that the backend is running.",
    );
  }
  return data as T;
}

const scenarioPath = (session: Session) => `/api/scenarios/${encodeURIComponent(session.scenario_id)}`;

export const api = {
  create: (body: CreateRequest) => request<Session & { scenario: Scenario }>("/api/scenarios", undefined, body),
  scenario: (session: Session) => request<Scenario>(scenarioPath(session), session),
  events: (session: Session, cursor?: string) => request<EventPage>(
    `${scenarioPath(session)}/events${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`, session,
  ),
  disrupt: (session: Session, body: Disruption) => request<{ invalidated_count: number }>(
    `${scenarioPath(session)}/disruptions`, session, body,
  ),
  optimize: (session: Session, revision: number) => request<Plan>(
    `${scenarioPath(session)}/optimize`, session, { expected_revision: revision },
  ),
  approve: (session: Session, planId: string) => request<{
    approved_revision: number;
    allocated_count: number;
    waitlisted_count: number;
  }>(`${scenarioPath(session)}/plans/${encodeURIComponent(planId)}/approve`, session, {}),
};

const storageKey = "fogrecover.session";

export function loadSession(): Session | null {
  try {
    const value = JSON.parse(window.sessionStorage.getItem(storageKey) ?? "null");
    if (typeof value?.scenario_id === "string" && typeof value?.scenario_token === "string") {
      return { scenario_id: value.scenario_id, scenario_token: value.scenario_token };
    }
  } catch {
    // Some browser settings disable storage. The API still works for the current page.
  }
  return null;
}

export function storeSession(session: Session | null) {
  try {
    if (session) window.sessionStorage.setItem(storageKey, JSON.stringify(session));
    else window.sessionStorage.removeItem(storageKey);
  } catch {
    // Fall back to holding the token in memory.
  }
}
