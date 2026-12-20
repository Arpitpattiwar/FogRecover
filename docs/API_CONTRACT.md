# FogRecover — Domain and REST API contract (v1)

Freeze this contract before parallel implementation. Use FastAPI/Pydantic and generated OpenAPI at /docs. Frontend defines matching TypeScript types. Coordinate documented schema changes. Samples are fictional.

## 1. Domain models

All datetime fields timezone-aware ISO 8601; compare as instants, display IST. IDs unique within scenario (max 64 chars). Money integer rupees, costs integer points, no real passenger PII.

### Passenger
| Field | Type | Meaning / validation |
|---|---|---|
| passenger_id | string | Unique fictional ID |
| origin, destination | string | Normalized distinct location IDs |
| original_service_id | string | Existing ORIGINAL service |
| original_arrival_time | datetime | Immutable original scheduled arrival |
| available_from | datetime | Earliest boarding |
| max_extra_fare | integer >=0 | Hard bound, rupees |
| max_extra_delay_minutes | integer >=0 or null | Optional hard bound |
| preferred_mode | TRAIN / BUS / ANY | Soft preference |
| accessibility_required | boolean | Hard accommodation constraint |
| status | ORIGINAL / AFFECTED / WAITLISTED / REALLOCATED | Domain state |
| active_service_id | string or null | Non-null only ORIGINAL/REALLOCATED |
| assignment_reference_arrival | datetime or null | Arrival at active booking creation; unchanged for retained booking |

### Service
| Field | Type | Meaning / validation |
|---|---|---|
| service_id | string | Unique synthetic ID |
| kind | ORIGINAL / RECOVERY | Legacy provenance retained for archived scenarios and plans. Shared-seat eligibility uses open capacity on any service. |
| transport_mode | TRAIN / BUS | P0 modes |
| origin, destination | string | Direct corridor |
| departure_time, arrival_time | datetime | Current schedule, arrival strictly later |
| original_departure_time, original_arrival_time | datetime | Immutable seed schedule |
| seat_capacity | integer 0..300 | Total simulated capacity shared by original and replacement bookings |
| recovery_seat_capacity | integer 0..300 | Legacy inventory field retained for stored plans and clients. Use `seat_capacity` for shared capacity. |
| additional_fare | integer >=0 | Mock incremental fare, ORIGINAL=0 |
| accessible | boolean | Mock capability |
| status | SCHEDULED / DELAYED / CANCELLED | Cancelled unavailable |

Service-view fields: `booked_count` includes all active bookings. `open_seat_count` is the remaining bookable capacity, also returned as `remaining_recovery_seats` for compatibility. `committed_recovery_count` still counts replacement bookings. Any future scheduled or delayed service with a positive open seat count has `available_for_recovery=true`.

### Cost policy

```json
{"delay_weight":1,"fare_weight":1,"preference_penalty":30}
```

Each 0..100. Defaults fixed in P0; optional adjustment if time, safe bounds and same policy for both algorithms. Display actual used policy.

### Scenario view

```json
{
  "scenario_id":"sc_example",
  "revision":1,
  "preset":"standard",
  "seed":42,
  "simulation_now":"2026-12-18T09:00:00+05:30",
  "delay_trigger_minutes":60,
  "data_mode":"SIMULATION",
  "cost_policy":{"delay_weight":1,"fare_weight":1,"preference_penalty":30},
  "passengers":[],
  "services":[],
  "summary":{
    "total_passengers":0,"original_count":0,"affected_count":0,
    "waitlisted_count":0,"reallocated_count":0,"action_required_count":0,
    "cancelled_services":0,"available_recovery_seats":0
  }
}
```

Empty arrays illustrate shape; create generates complete scenario. Status counts mutually exclusive; action_required_count=affected+waitlisted. Available recovery seats sum across available services (not specific to passenger eligibility). Initial revision 1; mutation+1. No token/hash in state.

### Plan outcome

```json
{
  "passenger_id":"P001","outcome":"ASSIGNED","service_id":"TR103",
  "delay_minutes":180,"additional_fare":300,"preference_mismatch":false,
  "assignment_cost":210,"waitlist_reason":null
}
```
WAITLISTED: service/delay/fare/preference/cost null, waitlist_reason NO_ELIGIBLE_SERVICE or CAPACITY_CONTENTION. ASSIGNED: all chosen-service components populated, waitlist_reason null. Example cost uses default policy, not actual result.

### Metrics
Counts/costs integer; allocation_rate number [0,1]; mean_delay_minutes number or null; execution_ms measured number.
- affected_count (recoverable count), allocated_count, waitlisted_count, allocation_rate, total_delay_minutes, mean_delay_minutes, total_additional_fare_rupees, total_assignment_cost, waitlist_penalty, penalized_objective_cost, preference_matches, preference_mismatches, preference_any_count, capacity_violations, hard_constraint_violations, execution_ms, eligible_edge_count, preserved_booking_count.
- service_usage[]: service_id, recovery_seat_capacity, prior_committed_count, newly_assigned_count, remaining_after_plan, available (false if cancelled or departed). In new plans every service is included, the existing `recovery_seat_capacity` column contains that service's total seat capacity, and `prior_committed_count` includes original and replacement bookings. Older stored plans retain their original inventory view. Effective remaining is zero if unavailable. No affected: zero counts, rate 0 (UI N/A), mean null.
- Optimize and plan-read responses add `seating_chain`. It contains one example sequence of assignment changes from the greedy plan to the optimized plan whenever the optimized plan seats more passengers. Each entry has `passenger_id`, `from_service_id` (null for a waitlisted passenger), and `to_service_id`. The server computes this response from both outcomes without storing additional plan data.

### Plan
```json
{
  "scenario_id":"sc_example","plan_id":"plan_example","base_revision":3,
  "status":"PROPOSED","created_at":"2026-12-18T09:01:00+05:30",
  "approved_at":null,"approved_revision":null,
  "cost_policy":{"delay_weight":1,"fare_weight":1,"preference_penalty":30},
  "optimized":{"outcomes":[],"metrics":{}},
  "greedy":{"outcomes":[],"metrics":{}}
}
```
Replace metrics with complete Metrics; outcomes exactly cover recoverable passengers. Persist optimized and baseline metrics/outcomes compactly. If size requires, omit persisted greedy outcomes after coordinating schema (greedy metrics required). is_stale computed on GET if PROPOSED and current revision differs. Approved records historical.

### Audit event
```json
{
  "event_id":"evt_1","type":"CANCEL","service_ids":["TR101","TR102"],
  "created_at":"2026-12-18T09:01:00+05:30","resulting_revision":2,
  "affected_passenger_ids":["P001"],"details":{"invalidated_count":1}
}
```
Type CANCEL/DELAY/CAPACITY_CHANGE/APPROVAL; approval details plan_id, allocated_count/waitlisted_count. Order revision then ID; real audit clock independent of simulation. Internal fingerprint never shown; token/hash never logged.

## 2. API routes

Base /api, JSON. Authentication except /health and scenario creation: X-Scenario-Token header. Return typed JSON direct object payload. Creation 201, other success 200. No global listing.

| Method | Route | Purpose |
|---|---|---|
| GET | /health | Process readiness/repository mode |
| POST | /api/scenarios | Create scenario and token |
| GET | /api/scenarios/{scenario_id} | Current state/view |
| POST | /api/scenarios/{scenario_id}/disruptions | Apply revisioned event |
| POST | /api/scenarios/{scenario_id}/optimize | Save proposed plan + baseline |
| POST | /api/scenarios/{scenario_id}/benchmark | Compare identical snapshot, read-only |
| GET | /api/scenarios/{scenario_id}/plans/{plan_id} | Read plan |
| POST | /api/scenarios/{scenario_id}/plans/{plan_id}/approve | Commit stored plan |
| GET | /api/scenarios/{scenario_id}/events | Audit history |

### Health
Returns {"status":"ok","repository_mode":"memory"} or dynamodb. A process-only health check must not imply a verified Dynamo connection. Clear 503 on unavailable dependency where applicable.

### Create
POST /api/scenarios
```json
{"preset":"standard","passenger_count":300,"seed":42,"delay_trigger_minutes":60}
```
Preset is `standard`, `counterexample`, or `fog_network`. Standard and multi-city accept 1–300 passengers and offer 50/100/300 in the UI. The counterexample accepts exactly 2 when explicitly provided. The bounded seed defaults to 42 and the delay trigger is 1–1440 minutes, default 60. The counterexample starts with affected bookings. The other two start with original bookings. The multi-city preset divides passengers across Delhi–Jaipur, Delhi–Agra, and Delhi–Chandigarh with distinct service IDs. Response 201:
```json
{
  "scenario_id":"sc_example",
  "scenario_token":"opaque_one_time_secret",
  "scenario":{"scenario_id":"sc_example","revision":1,"data_mode":"SIMULATION"}
}
```
scenario is full ScenarioView; abbreviated here. Random high-entropy token and scenario ID, store hash only. Creation not idempotent by design: no automatic repeat on network ambiguity; user can create fresh.

### Disruption
POST /api/scenarios/{scenario_id}/disruptions
```json
{"event_id":"evt_1","expected_revision":1,"type":"CANCEL","service_ids":["TR101","TR102"]}
```
Other variants, one service:
```json
{"event_id":"evt_2","expected_revision":2,"type":"DELAY","service_id":"BS201","delay_minutes":90}
```
```json
{"event_id":"evt_3","expected_revision":3,"type":"CAPACITY_CHANGE","service_id":"BS202","new_capacity":90}
```
Discriminated union. CANCEL accepts distinct known IDs and applies atomically. DELAY accepts positive minutes from 1 to 1440. CAPACITY_CHANGE sets the total seat capacity of any disruptable service, from 0 to 300, with all active bookings as the minimum. Reject cancelled or departed targets, unknown or duplicate IDs, unexpected fields, and stale revisions. A repeated event ID with the same normalized payload and revision returns the original result. A conflicting payload returns 409. Response:
```json
{"event_id":"evt_1","resulting_revision":2,"invalidated_count":300,"affected_passenger_ids":[],"status":"APPLIED"}
```
IDs actually populated; abbreviated sample. Frontend refresh state after success, no state mutation on failure.

### Optimize
POST /api/scenarios/{scenario_id}/optimize
```json
{"expected_revision":2}
```
Optional cost_policy only if supported, else use defaults. Strong state read; mismatch 409. Run both algorithms on identical problem, validate, save PROPOSED plan with base_revision and unique ID; return full Plan. No state version increment or seat use. Synchronous small solve. If no optimal result, error 503/500, not fake partial optimum. Stale proposal cannot be approved.

### Benchmark
POST /api/scenarios/{scenario_id}/benchmark body same expected_revision (and optional policy). Return base_revision, preset, seed, cost_policy, optimized metrics, greedy metrics (optional outcomes). No plan/state write; use same snapshot. UI can use plan comparison directly.

### Plan read and approval
GET returns full Plan with is_stale boolean. POST approve body {}. Use stored plan, NOT caller assignments. On already approved, return original approved result even if state advanced; no side effects. Otherwise validate and commit atomically per architecture. Return:
```json
{"plan_id":"plan_example","status":"APPROVED","approved_revision":3,"allocated_count":270,"waitlisted_count":30}
```
Numbers illustrative. Stale -> 409 STALE_PLAN; empty -> 422 EMPTY_PLAN; invalid plan -> error and no partial commit. UI disallows approve while empty or pending request.

### Events
GET /events optional limit 1..100 default 100, opaque cursor if paginated. Response {"events":[],"next_cursor":null}, actual events sorted revision ascending within returned batch; if truncated, expose next_cursor or has_more. Do not claim all history if capped.

## 3. Frontend user experience and API integration

- Landing/dashboard: "FogRecover — transport disruption simulator", persistent simulation indicator. Create preset/seed/count; sessionStorage or memory stores per-scenario token/ID only, clear on create/reset. Auth header attached; never use query string or console logging.
- Dashboard: status counts, service table (route, schedule IST, mode, status, recovery seats), affected and waitlisted distinct, event timeline. Counts from API; do not confuse nominal seats and effective current availability.
- Simulator: pick valid service(s), cancel/delay/capacity inputs; validate forms, confirmation for simulation mutation; disable pending; generate one event ID and reuse exact request on retry, refresh after success/conflict.
- Plan preview: button for affected/waitlisted >0; show base revision, PROPOSED vs APPROVED, greedy and optimized actual outcomes/metrics; inspect assignments, waitlist reason, capacity usage and policy. No proposed action shown as committed. Approve then refetch. Stale plan prompts fresh plan; no automatic acceptance.
- Analytics: responsive Recharts comparison counts, weighted costs, total/average delay, fare and measured solver time. State same snapshot/seed, compare counts first, no fake or unsupported performance claims. Show no affected/empty/tie states.
- Event feed: real audit timestamps, revision, type, invalidated count, approved ID. On second disruption show affected newly and previous valid confirmed reservations preserved.
- Visual style: original operations console, restrained slate/blue, status text and semantic color, keyboard controls, legible information, mobile usable. Avoid filler copy/decoration, no generic landing or stock pictures for data dashboard.
- Handle 422, 409, network, 401/404, operational errors; actionable controls; all buttons actually wired. No mock-only frontend. Use typed API client; fetch after writes, manual refresh; no aggressive polling.

## 4. Error schema
```json
{"error":{"code":"STALE_PLAN","message":"Scenario changed; generate a fresh recovery plan.","details":{"current_revision":4,"expected_revision":3}}}
```
- 401 MISSING_TOKEN/INVALID_TOKEN (no token leakage); 404 SCENARIO_NOT_FOUND/PLAN_NOT_FOUND.
- 409 REVISION_CONFLICT, IDEMPOTENCY_CONFLICT, STALE_PLAN.
- 422 VALIDATION_ERROR, INVALID_DISRUPTION, CAPACITY_BELOW_RESERVED, EMPTY_PLAN.
- 429 RATE_LIMITED if configured at public proxy.
- 500 INTERNAL_ERROR or 503 SOLVER_FAILURE/REPOSITORY_UNAVAILABLE; sanitized logs with request ID, no stack/keys to client.
- Normalize framework validation errors where practical; if framework schema differs, client handles known format.
- GET latest on conflict; no automatic approval; preserve event ID and same request on retry.

## 5. Integration contract
Tests run without AWS: health/create/get with token; all mutation variants; no partial writes; duplicate event and mismatched event ID; plan generation read-only; same-revision competing plans; retry approval; stale conflict; exact status/metrics fields; isolated scenarios. Verify AWS path only with authorized test resources.
