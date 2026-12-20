# FogRecover

FogRecover simulates how a transport operator can recover passenger bookings after a winter fog disruption. It assigns fictional passengers to direct replacement services with limited seats and compares the proposed plan with a reproducible greedy baseline.

## Demo

Start with the **two-passenger counterexample**. The scoreboard shows two passengers seated by the optimizer and one by greedy. The explanation shows P001 taking service B so P002 can take service A. Then use a standard scenario to show that original and replacement bookings share each vehicle's seats, and that approval preserves existing eligible bookings.

Use **Multi-city fog** to demonstrate Delhi–Jaipur, Delhi–Agra, and Delhi–Chandigarh in the same scenario. For a 300-passenger run, cancel both original trains in Jaipur and Agra, then generate and approve a plan. Increase the capacity of `JAI-TR103` to 48 and replan. Only Jaipur passengers can use those extra seats.

On AWS, EC2 serves the dashboard and runs FastAPI and OR-Tools. DynamoDB stores scenarios and plans. Committed disruptions that reopen bookings flow through DynamoDB Streams, the alert Lambda, EventBridge and SNS. The [AWS runbook](infrastructure/aws-setup.md) covers deployment and cleanup. The [alert runbook](infrastructure/operator-alerts/README.md) covers the operator subscription and email test.

## Run with Docker

From the workspace root with Docker Desktop running:

```powershell
docker compose up --build -d --wait
```

Open [localhost:8080](http://127.0.0.1:8080). The default memory mode works without AWS credentials. Scenario data is cleared when the backend process restarts. Use `docker compose down` to stop the stack.

To try persistent storage on the same computer, stop the memory stack first and start the DynamoDB Local override:

```powershell
docker compose down
docker compose -f compose.yaml -f compose.dynamodb-local.yaml up --build -d --wait
```

The override initializes DynamoDB Local automatically and keeps its data in a named Docker volume. Use the same two `-f` arguments for `restart`, `logs`, and `down`. For deployment with a live AWS table, see the [EC2 deployment runbook](infrastructure/aws-setup.md).

## Run without Docker

Use Python 3.12. The following PowerShell commands assume a working `python` command and a shell opened at the workspace root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend
```

Open the interactive API docs at [localhost:8000/docs](http://127.0.0.1:8000/docs). Use a single backend process in memory mode. Its scenarios are cleared when that process stops.

With the backend running, start the dashboard from a second PowerShell window using Node.js 22.

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

Open [localhost:5173](http://localhost:5173). The Vite dev server forwards API requests to the local backend. In the dashboard, create the standard scenario, select the original services in the simulator, and confirm the cancellation. Generate and approve the optimized plan. Cancel a recovery service that has approved bookings, then generate a new plan to see how many bookings were preserved.

## Verification commands

Run tests and tools from the workspace root. The smoke command uses the running local API and creates a fresh fictional scenario each time.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe backend/scripts/smoke.py
$env:PYTHONPATH = (Resolve-Path backend).Path
.\.venv\Scripts\python.exe backend/scripts/benchmark.py
```

From `frontend`, run the TypeScript check, production build, and browser tests. Playwright starts a separate API and Vite server for the browser tests. The following configuration uses a locally installed Chrome.

```powershell
npm.cmd run typecheck
npm.cmd run build
$env:FOGRECOVER_PYTHON = (Resolve-Path '../.venv/Scripts/python.exe').Path
$env:FOGRECOVER_BROWSER_CHANNEL = 'chrome'
npm.cmd run test:e2e
```

If Chrome is unavailable, run `npx.cmd playwright install chromium` and leave `FOGRECOVER_BROWSER_CHANNEL` unset. The tests cover the live create, cancel, preview, approve, and replan flow, stale approvals on a narrow viewport, and retries after a lost disruption response.

To run the browser suite against the built Docker app, set `$env:FOGRECOVER_E2E_BASE_URL = 'http://127.0.0.1:8080'` before running `npm.cmd run test:e2e`. From the workspace root, run `./.venv/Scripts/python.exe backend/scripts/smoke.py --base-url http://127.0.0.1:8080 --expect-mode memory` for an HTTP-only smoke test. Use `--expect-mode dynamodb` with the DynamoDB Local override.

## How recovery works

The simulator creates seeded passenger constraints and service inventories. A cancellation or sufficiently large delay can reopen a booking. The solver considers affected and waitlisted passengers and removes committed seats from the available inventory.

Each eligible passenger and service pair becomes an arc in a min-cost flow graph. The waitlist penalty exceeds the highest possible total assignment cost, so the solver prioritizes accommodating passengers before minimizing added delay, fare, and preference penalties. The greedy baseline visits passengers in ID order and picks each passenger's cheapest available service. Both use the same candidate graph.

Previewing or benchmarking leaves bookings unchanged. Approval revalidates the stored plan and checks its revision. The memory backend commits under a lock, and the AWS backend uses a conditional DynamoDB transaction. Later disruptions release invalidated bookings and preserve the rest. Each scenario has a separate access token.

After a capacity change, the dashboard shows the seat difference and links to the recovery plan when passengers still need a booking. Generate and approve a fresh plan to reallocate eligible passengers.

Trains and buses share one seat pool per service. The inventory displays booked and open seats, and the solver can propose any eligible open seat on a direct service. Existing scenarios load with their original services' capacity set to the number of active bookings on those services, so the upgrade adds no unplanned spare seats.

The plan scoreboard compares seated counts. When the optimizer seats more passengers, the comparison shows one sequence of assignment changes that frees a seat for someone the greedy plan would waitlist.

An optional [operator alerts stack](infrastructure/operator-alerts/README.md) sends simulated delays and cancellations that reopen bookings to confirmed SNS email subscribers. It uses the existing DynamoDB audit stream and can be deployed independently of the EC2 application.

Use **Export CSV** in the recovery plan comparison to download the displayed snapshot. The CSV includes one row per solver with the simulation seed, snapshot revision, plan status, cost policy, and aggregate metrics. The browser test checks a proposed plan export and an approved replan export against their API responses.

## Verification and scope

The same React and HTTP workflow runs with in-memory storage, DynamoDB Local, or AWS DynamoDB. The final build passed 36 backend tests, the frontend typecheck and build, and seven browser tests plus the recovery smoke test in each local Docker mode.

On live EC2, the 300-passenger multi-city test reopened 200 bookings across Jaipur and Agra. The optimizer seated 178 affected passengers versus 171 for greedy. Adding Jaipur seats reallocated 11 more. All 100 Chandigarh bookings were preserved and 11 Agra passengers remained waitlisted. An earlier AWS test verified that approved plans and audit events survived a backend restart, and a separate simulated delay delivered the matching SNS operator email.

The [benchmark results](artifacts/benchmark_results.json) record 19 reproducible cases. For seed 42, the standard 300-passenger benchmark seats **270 with the optimizer and 257 with greedy**. All passenger and service data is fictional, and replacements are direct services.

## Credits

The project uses React, TypeScript, FastAPI, OR-Tools, Docker, Nginx, and AWS services. OpenAI Codex assisted with development, testing, deployment, and documentation.
