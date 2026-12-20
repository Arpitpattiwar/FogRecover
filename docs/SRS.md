# Software Requirements Specification — FogRecover
**Version:** 1.0 / MVP baseline  
**Audience:** Codex, team of three, reviewers  
**Product:** FogRecover — From travel disruption to coordinated passenger recovery

## 1. Purpose and context

Winter fog can disrupt transport schedules, and recovery capacity is limited. Individually choosing the best alternative for every affected traveler independently can waste capacity or strand passengers who have fewer feasible alternatives. FogRecover is a decision-support simulator for operators to assess a disruption, find coordinated direct replacement-service assignments, compare a deterministic baseline to an optimized plan, approve the plan, then replan after subsequent disruptions. The project is for the WeMakeDevs x AWS Winter Hacks, Dec 17–20, 2026 (submission by end of Dec 20 IST per the event page). The goals are a strong engineering demonstration and a competitive submission. No claim of guaranteed prizes or interviews.

**Product hypothesis:** Global, capacity-aware optimization can improve allocation relative to a naive sequential baseline on selected reproducible scenarios. Tests demonstrate behavior in simulation, not validated operational impact in real passenger networks.

### 1.1 Stakeholders and actors

- **Transport operations coordinator:** creates a scenario, changes service state, views/approves a plan.
- **Hackathon developer/tester:** generates reproducible fixtures, verifies solver correctness and metrics, inspects implementation.
- **Judge:** explores the simulator; sees evidence, architecture, limitations, and the AWS persistence path.
- Passengers are fictional data records, not authenticated application users. Operators are demo users, not actual railway/airline agents.

### 1.2 Goals and success criteria

- Present one end-to-end workflow in under three minutes: disruption -> proposed assignments -> benchmark -> approval -> secondary disruption -> preserved/replanned assignments.
- Every affected passenger has exactly one outcome: one eligible replacement or explicit waitlist.
- No service over-capacity, incompatible routes, duplicate active allocations, violations of hard eligibility rules, accidental changes to unaffected confirmed passengers, or stale-plan commits.
- Reproducible scenarios and actual benchmarks; demonstrate that the solver accommodates at least as many passengers as greedy on the same input. On equal accommodation counts, the optimal cost is no higher. Execution time is measured, not promised.
- Local mode works without AWS; cloud mode persists state through AWS DynamoDB, with EC2 hosting. Target full P0 within approximately 60 person-hours.

## 2. Scope

### P0 (mandatory)
1. Create/reset via fresh deterministic simulations, selectable passenger count 50/100/300, including a small counterexample fixture.
2. Operations dashboard: passenger/status counts, service status, available recovery seats, action-required summary, event history.
3. Disruption injection: cancel, delay, adjust **recovery** seat capacity; validate rules.
4. Greedy and OR-Tools min-cost flow using identical eligibility/cost inputs.
5. Preview plan, metrics, assignments and reasons; no side effects.
6. Approve plan atomically; reject stale revision and support retry safety.
7. Replan after a second disruption while preserving valid committed reservations.
8. Backend and frontend complete workflow, realistic fictional fixtures, tests, Docker local startup, AWS support/deployment runbook.
9. Navigation, empty/error/loading states, simulation warning, reproducible demonstration.
10. Basic ownership/access isolation for public demo, no real PII.

### P1 (only after P0)
- CloudWatch dashboard/log shipping, CSV benchmark export, optional weather-context display (clearly distinguish actual contextual weather from simulated transport data), more scenario presets, passenger notification previews, AI-generated evidence-grounded summaries.
- None is required; do not implement at the expense of P0.

### Explicitly out of scope
Actual ticket purchase/cancellation/refunds; genuine schedule/inventory APIs; live fog forecasting; real customer records; passenger mobile app; multi-leg itineraries/shared-leg capacity coupling; household/group seats; agentic LLM flows; production-grade disaster recovery; multi-tenant enterprise auth/RBAC; microservices/Kubernetes; automatic real-world communications.

## 3. Operating assumptions and vocabulary

- A scenario has a virtual clock, fixed in P0; all times timezone-aware ISO 8601, display in IST. Compare timestamps as instants, not strings; optional later clock advancement is out of scope.
- One passenger = one seat; only direct replacement services matching origin AND destination. No connections or group guarantees.
- Each simulated service has one seat capacity shared by its original and reallocated passengers. Any service with open seats can accept a direct replacement booking if it meets the passenger's eligibility constraints.
- Open seats equal seat capacity minus all active bookings on the service. Cancelled and departed services provide zero open seats. Proposed plans leave capacity unchanged.
- Active passenger statuses: ORIGINAL (valid original booking), AFFECTED (no valid active booking), WAITLISTED (committed no eligible assignment in prior plan), REALLOCATED (approved valid replacement). Affected/waitlisted have no active service. ORIGINAL/REALLOCATED have exactly one active service.
- A service has SCHEDULED, DELAYED or CANCELLED status; a delayed service can remain eligible. A departed service (departure <= simulation clock) cannot be disrupted in P0. Services with departure before the passenger can board cannot be proposed.
- Delay trigger is configurable integer, default 60 minutes. Each active booking stores assignment-reference arrival timestamp. A delay event adds positive minutes to current departure and arrival. Reopen bookings on that service if total extra arrival delay relative to booking-reference arrival >= trigger OR hard eligibility becomes invalid (e.g., maximum extra delay if supplied). Preserve other assignments. The booking reference is unchanged for retained bookings and reset on a new approved booking. No safety inference.
- Cancellation invalidates every active booking on that service (provided it has not departed) and makes it unavailable.
- Capacity changes set the total simulated seats of any scheduled or delayed service that has yet to depart. Reject a value below the number of active bookings with 422. A capacity increase makes seats eligible for a fresh plan. Approval is still required before allocating them.
- A new scenario starts normally with zero affected; demo disruption cancels two mock original services in one atomic event or two events. Users can also create a fresh scenario rather than deleting previous data.

## 4. Functional requirements

| ID | Requirement | Acceptance |
|---|---|---|
| FR-01 | Create a seeded scenario from supported presets and passenger counts. | Same preset/seed/count produces identical domain data ignoring resource IDs/time metadata. Valid state and unique service/passenger IDs. |
| FR-02 | View scenario state with current revision, virtual clock, passengers, services and summary. | Counts derived from state; recovery reserved+remaining matches capacity; cancelled service clearly unavailable. |
| FR-03 | Inject cancellation, delay, or capacity-change event. | Validate input and revision; changes atomic; affected passengers released correctly; original unrelated/valid recovery bookings unchanged. Repeated event ID+same payload returns original recorded result. |
| FR-04 | Generate plan for AFFECTED/WAITLISTED passengers. | From a consistent snapshot; free seats exclude valid approved bookings; every feasible passenger/service edge generated; each outcome exactly one; solver status checked. |
| FR-05 | Maximize accommodated passengers then minimize assignment cost. | Correct two-passenger counterexample; no legal assignment lost merely because of a cheaper waitlist. |
| FR-06 | Generate equivalent greedy baseline. | Stable ascending passenger ID order; lowest feasible cost, tie by service ID; uses same capacity, cost and rules. |
| FR-07 | Preview plan and compare both approaches. | Show proposed assignments, waitlist reasons, service capacity usage, actual computed metrics; not yet committed. |
| FR-08 | Approve valid non-stale plan. | Re-check eligibility/seat invariants; verify base_revision matches; update state+plan+audit atomically; increment revision exactly once. Same approved plan retry returns success with original approval revision; different stale plan gets 409. |
| FR-09 | Replan dynamically after disruption. | Only affected and waitlisted passenger IDs enter optimization. Valid approved assignments remain locked; invalidated seats released; no silent changes to others. |
| FR-10 | Audit events. | Show chronological disruption and approval audit entries including event IDs, revision, counts, timestamp and details. Duplicate retries do not duplicate effects. |
| FR-11 | Support local and AWS repository backends. | Same API contract in both modes; local in-memory no AWS account; persistence across backend restart in AWS mode. |
| FR-12 | Enforce demo ownership. | Create returns opaque per-scenario write/read token; following requests require it. Store only token hash in DB; browser sessionStorage or in-memory, never query string/log. 401/404 on invalid credentials; no real users/PII. |
| FR-13 | Render responsive operator UI. | Dashboard, simulator, proposed recovery plan, analytics; action buttons respond to live APIs; disabled loading state; errors visible and recoverable; simulation label always visible. |
| FR-14 | Support health endpoint and smoke run. | /health reports process readiness, repository mode, not secrets; actual workflow can be replayed with a curl/script. |
| FR-15 | Record evaluation evidence. | Benchmarks on same snapshot with seed and cost configuration; store/export measured results. Never invent metrics or imply real-world efficacy. |

## 5. Nonfunctional requirements

| ID | Requirement and verification |
|---|---|
| NFR-01 Correctness | All hard constraints enforced both solver and approval validator; tests for no alternatives, no affected, scarce capacity, all cancel, and duplicate IDs. |
| NFR-02 Performance | Target interactive response for 300 passengers and up to 60 services. Measure solver and API latency. Bound inputs, costs, and sizes, and show progress in the UI. |
| NFR-03 Consistency | Versioned state and logically atomic updates; no overbooking or stale commit. In-memory uses a lock; DynamoDB conditional transaction. |
| NFR-04 Reliability | Data, network, solver and concurrency errors return meaningful structured error; no partial application. Avoid automatically retrying non-idempotent writes. |
| NFR-05 Security/privacy | Fictional IDs only; token hashes, constant-time check where practical; HTTPS for internet-facing writable instance, least-privilege IAM, no secrets in git/logs. Rate limit creation in public demo; bound resource use. |
| NFR-06 Usability | A new user can find disruption -> preview -> approve without explanation; accessible labels, keyboard support, sufficient contrast; no unsupported controls. |
| NFR-07 Maintainability | Domain/optimizer/repository/API separated; pure deterministic algorithms; typed schemas/client; dependency lockfiles; useful README and code comments. |
| NFR-08 Deployability | Docker Compose/local instructions plus AWS path; environment-based repository mode; verify builds and note untested dependencies. |
| NFR-09 Cost | Minimize AWS footprint, no hard cost guarantees; verify credits and region availability; document running resources and teardown. |
| NFR-10 Transparency | Simulation always visible; calculated metrics clearly labeled; describe assumptions and fairness limits. No fake live transport data. |

## 6. Acceptance scenarios

A. **Counterexample:** P1 eligible for A/B; P2 eligible only for A; A/B each 1 seat. Greedy assigns P1->A and waitlists P2. Min-cost flow assigns P1->B, P2->A. See fixture and optimizer spec.

B. **Shortage:** 300 affected, eligible replacement capacity totaling 270. At most 270 accommodated. Exactly 270 only if the compatibility graph permits it; waitlist explicit, no overselling.

C. **Secondary disruption:** Approve plan. Cancel one replacement with active passengers. The affected rejoin solver with old waitlist. Unaffected bookings remain byte-equivalent in booking identity/reference, and residual capacity is calculated correctly.

D. **Stale plan:** Two proposed plans from revision r. Approve A and then B. A moves scenario to r+1; B fails with 409; no duplicate reservations or audit side effect. Retry A returns original committed result.

E. **Persistence:** AWS mode: create scenario, inject, plan, approve, restart backend; state remains queryable with original token. If cloud not accessible, label unverified rather than claiming this passed.

F. **Unauthorized access:** Different scenario token never reads/mutates another scenario. Local and cloud behavior match.

## 7. Risks, limitations and exclusions

- Simulated counts/operational constraints do not validate airline/rail operations or actual travel suitability. Do not label simulated services as live.
- Per-person allocation ignores family/group coupling, indirect travel and inter-operator negotiation.
- Optimizing global weighted cost may not optimize each person's preference; make weights visible, do not claim fairness. Accessibility is a hard eligibility constraint, not inferred from sensitive traits.
- Single EC2 is a demo-sized deployment and single point of failure. Aggregate snapshot design is consciously bounded; production would normalize entities, use event/job processing, robust auth and durable queues as appropriate.
- A meaningful baseline can be worse by construction for some cases; use varied seeded tests, report ties and cases where greedy is equal. Compare totals only in context of accommodated count.
