# FogRecover — Optimization and evaluation specification

## 1. Pure engine contract

This module is the technical core. It has no HTTP, AWS, UI, database, network, or global random state. It receives a validated scenario snapshot and a cost policy and returns a proposed plan; it never mutates bookings. Use timezone-aware datetime, ints for money in rupees and costs, stable IDs, and pure unit-testable functions. Use OR-Tools Python SimpleMinCostFlow; verify installed API version. See Google OR-Tools official assignment example: https://developers.google.com/optimization/flow/assignment_min_cost_flow .

Suggested public functions (exact Python signatures may use typed Pydantic/dataclasses):
- recoverable_passengers(snapshot) -> list[Passenger] sorted by passenger_id, only AFFECTED/WAITLISTED.
- remaining_capacity(snapshot) -> dict[service_id, int] after subtracting active original and replacement bookings; cancelled and departed services are unavailable.
- is_eligible(passenger, service, sim_now, capacity) -> bool and reason codes.
- assignment_components(passenger, service, policy) -> delay_minutes, fare_rupees, preference_mismatch, integer_cost.
- build_problem(snapshot, policy) -> immutable normalized problem with candidate edges and residual capacities.
- greedy(problem) -> outcome list.
- min_cost_flow(problem) -> outcome list.
- validate_plan(snapshot, plan, policy) -> success or structured domain error.
- compute_metrics(problem, outcomes, timing_ms) -> metrics; compare(plans) uses SAME problem.
- No solver calls in the frontend; never trust a UI-calculated assignment or capacity count.

## 2. Input normalization and validation

- Sort passengers and recovery services by IDs; IDs unique, strings constrained; reject invalid duplicate IDs. Reject malformed/naive datetimes; compare timezone-aware instants (use UTC internally), display IST.
- All money and costs are nonnegative integers. The scenario limit is 300 passengers and 60 services. The solver checks the internal 64-bit cost range. Maximum extra fare is 100,000 rupees, and service durations are bounded at seven days.
- Check snapshot invariants before graph creation: no duplicate active allocations, statuses and active service IDs consistent, valid references, original/recovery types consistent, capacity nonnegative and recovery bookings <= capacity. Affected/waitlisted have no active service; valid original & reallocated have one.
- For each service, residual capacity is its seat capacity minus active ORIGINAL and REALLOCATED bookings. Exclude cancelled and departed services. A service with zero residual capacity contributes no assignment edges.
- Per passenger and service, both origins and destinations match exactly normalized IDs; require service status SCHEDULED or DELAYED, departure > sim_now (strictly), departure >= passenger.available_from, additional_fare <= passenger.max_extra_fare, accessible if required, and delay <= max_extra_delay_minutes if not null. Compute added delay max(0, ceil((service.arrival_time - passenger.original_arrival_time)/60 seconds)).
- Preference mode ANY means no penalty; TRAIN/BUS preference mismatch is a soft penalty, not exclusion.
- Exhausted capacity and eligibility are separate concepts. Explain waitlist as NO_ELIGIBLE_SERVICE if no matching candidate with available residual seats and hard conditions, otherwise CAPACITY_CONTENTION if candidate exists but another allocation consumed capacity. Could add reason detail counts without claiming the only causal constraint. No auto-bookings or real accessibility claims.

## 3. Cost policy

Default policy:
- delay_weight = 1 cost point / added minute.
- fare_weight = 1 point / 10 rupees extra fare (round up).
- preference_penalty = 30 points for any preference mismatch.
- Unitless integer assignment cost C(i,j) = delay_weight * delay_minutes + fare_weight * ceil(additional_fare / 10) + preference_penalty * (preferred_mode not ANY and mismatch).
- Policy weights are nonnegative bounded integers, default used across algorithms; UI can display these values. Optional controlled adjustment if time permits: bounded 0..100 for weights/penalty and use same policy for both algorithms. Zero weights allowed; guard solver against overflow.
- Arrival earlier than original arrival: added delay is zero; do not introduce negative costs or misleading delay credit. Fare is *additional* cost in fictional rupees. All comparisons in simulation.
- No inferred priorities, medical status, age-sensitive preferences, or automated discrimination. This is not a fairness optimizer, and cost optimization is subordinate to maximized accommodation.

## 4. Model

Let N=number of recoverable passengers. Let J be eligible recovery services with positive residual capacity.
- x_ij = binary choice of a feasible service.
- u_i = binary waitlist choice.
- Constraints: sum_j x_ij + u_i = 1 for every i; sum_i x_ij <= R_j for every service j; ineligible pairs are not decision edges.
- Primary objective maximize sum_i sum_j x_ij.
- Secondary objective minimize total C(i,j) for assignments at that accommodated count.
- Equivalent single objective minimize sum x_ij*C(i,j) + M*sum u_i, with M=N*Cmax+1, where Cmax=max eligible edge costs or 0 when no edges. Because every feasible assignment total is in [0, N*Cmax], sacrificing one accommodated passenger cannot be rewarded by any cost decrease. Verify integer/objective range before invoking solver; 64-bit costs/supply, conservative caps.
- N=0: return empty plan with zero metrics and do not invoke solver. All passengers without candidate edges: use waitlist arcs. Treat solver non-optimal or failed as error; never silently return or approve an alleged optimized partial solution.

Graph:
source -> each passenger (capacity 1/cost 0)
passenger -> each eligible service (capacity 1, cost C)
passenger -> waitlist (capacity 1, cost M)
each service -> sink (capacity R_j, cost 0)
waitlist -> sink (capacity N, cost 0)
source supplies N; sink demands N; all others zero.
Use one node per source/passenger/service/waitlist/sink; retain edge index -> IDs to decode only positive-flow passenger-to-service and passenger-to-waitlist edges. Each decision arc flow integral.
OR-Tools returns minimum-cost optimal flow for this graph when solver reports OPTIMAL. Min-cost flow is appropriate for the restricted direct independent-seat assignment; multi-leg couplings/group bookings need a different model.

## 5. Greedy baseline

- Iterate passengers sorted ascending by ID.
- For each, consider only candidate eligible edges whose residual capacity is still positive.
- Choose smallest (integer_cost, service_id); decrement temporary capacity.
- If no candidate, waitlist; retain original reason/detail logic.
- Use the same waitlist M, cost policy, remaining capacity, original times, and hard constraints as the optimizer.
- Never compare a greedy version with an unfairly weaker feasibility policy; it is a transparent simple baseline, not a claim about actual operator algorithms.

## 6. Dynamic recovery and approval invariants

- Proposed plan always lists exactly all recoverable IDs and no others, contains snapshot base_revision and policy.
- Existing valid approved bookings (ORIGINAL or REALLOCATED) are excluded from graph and retained; subtract approved recovery bookings before planning.
- Cancellation triggers release only for passengers assigned to that service. Delay invalidates on threshold/eligibility per SRS. Capacity reductions below reserved seats are rejected. Waitlisted passengers may be reconsidered on every new plan.
- Before approval, load strongly consistent scenario state; validate exact plan coverage, status and stored policy; recompute edge eligibility, time, cost, delay, additional fare, residual usage; validate no duplicate passenger/service assignment and derived metrics. Never accept client-provided assignment data to commit.
- Validate base_revision == current revision. Commit state increment, plan approval and audit event atomically. If stale, prompt fresh optimization. No invisible changes to unaffected bookings.
- Preserve original_arrival_time across all replans so delay metric reflects final deviation from original plan. On booking approval save assignment_reference_arrival (then-current service arrival); for subsequent delay triggering compare against that reference. Additional fare is entire mock incremental fare from original booking for candidate replacement, not cumulative actual payments. No monetary settlement.

## 7. Outputs and explanations

Every outcome: passenger_id; outcome ASSIGNED or WAITLISTED; service_id|null; delay_minutes|null; additional_fare|null; preference_mismatch|null; assignment_cost|null; waitlist_reason|null. A proposal is not a ticket; human-approved plans only mutate mock records.
- Assigned explanation: show objective components, route eligibility, capacity usage in plan; wording "selected by global optimizer", not necessarily best independent choice.
- Waitlisted reason: candidate unavailable due to hard eligibility/no residual capacity versus capacity contention; avoid claiming individual causal fairness.
- Do not use an LLM to rationalize assignments, since it might invent facts.

Metrics per solver run, same snapshot:
- affected_count (recoverable passenger count)
- allocated_count, waitlisted_count, allocation_rate (0 when no affected; label no passengers rather than misleading 0% failure)
- total_delay_minutes, mean_delay_minutes (null if none assigned), total_additional_fare_rupees
- total_assignment_cost (assigned edges only); penalized_objective_cost = total_assignment_cost + M * waitlisted_count
- preference_matches, preference_mismatches (optionally separate ANY count; define match as explicitly selected mode == service, ANY excluded)
- capacity_violations (must be 0), hard_constraint_violations (must be 0)
- execution_ms measured using perf_counter; label solver-only vs full request.
- service_usage: recovery service id, recovery_seat_capacity, prior_committed_count, newly_assigned_count, remaining_after_plan (cancelled/departed marked unavailable; count of nominal remaining not bookable), per-service totals.
- Include preserved_booking_count (all valid current ORIGINAL/REALLOCATED not touched), snapshot revision, preset, seed, policy, N and eligible edges.
- Compare coverage BEFORE cost/delay. Mean delay comparisons may reflect different admitted populations; show counts and annotate. Optimized should accommodate >= greedy, and when coverage equal, its overall assignment cost <= greedy. Individual delays, total fare or mean delay may increase even when weighted objective improves. Never mechanically claim every metric improved.

## 8. Reproducible example

Use examples/counterexample.json.

Both A and B have 1 recovery seat. P1 eligible A and B. P2 eligible only A (extra fare limit zero). For P1, A costs 30 (30 delay minutes), B costs 50 (40 delay + 10 fare cost units). For P2, A costs 40. N=2, Cmax=50, M=101. Greedy sorted P1 then P2: P1->A, P2 waitlisted, objective 131. Optimized: P1->B, P2->A, 2 allocated, objective 90. This is a computed expected fixture result, not a measured performance claim.

## 9. Simulator and benchmark scenarios

- Default route Delhi -> Jaipur, fictional IDs TR/BS, all schedules and capacity clearly synthetic. Include route diversity (e.g. Delhi -> fictional second destination label or a clearly labeled mock route) in tests, not required for default demo.
- Normal initial scenario: count N passengers evenly split into two ORIGINAL services, two eligible original services all booked; recovery alternatives 4 services, seat pools scaled proportionally to N, default 300 uses 100/80/60/30 = 270 seats. Include at least one other inactive service optionally. Mix time/fare/transport/accessibility preferences using random.Random(seed), and at least one constrained subset. Ensure generated input is valid.
- Fixture times > simulation clock, original baseline arrival, alternatives with varying delays and extra fare; no real schedules. Default seed reproducibly generates variation. Add scenarios where total capacity exceeds demand and where no candidates exist.
- Disruption: atomic cancel both original services (then 300 affected) or sequential. Show benchmark computed results. Approve plan, then cancel recovery service with allocations; increase or inject capacity via allowed capacity-change on still scheduled alternative, rerun. Provide one alternative with spare/expandable pool to demonstrate recovery; never create a real new scheduled transport service (optional P1).
- Evaluate 50/100/300, multiple seeds, include equality/tie cases. A single demo can showcase improvement but writeup must not cherry-pick only favorable tests as evidence of broad efficacy.
- Store actual results in artifacts/benchmark_results.json or CSV using a repeatable script. Do not prefill fake performance/timing. Include hardware/runtime environment where available.
