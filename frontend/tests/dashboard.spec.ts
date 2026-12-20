import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import type { Disruption, Plan, Preset, Scenario, Session } from "../src/api";

async function createScenario(page: Page, preset: Preset = "standard") {
  await page.goto("/");
  await page.getByLabel("Scenario preset").selectOption(preset);
  const created = page.waitForResponse((response) => response.url().endsWith("/api/scenarios")
    && response.request().method() === "POST");
  await page.getByRole("button", { name: "Create scenario" }).click();
  const response = await created;
  expect(response.status()).toBe(201);
  const result: Session & { scenario: Scenario } = await response.json();
  await expect(page.getByRole("heading", { name: "Disruption simulator" })).toBeVisible();
  return result;
}

const summary = (page: Page, name: string) => page.getByRole("article", { name, exact: true });

async function verifyComparisonDownload(page: Page, plan: Plan, status: Plan["status"]) {
  const downloaded = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export CSV" }).click();
  const download = await downloaded;
  expect(download.suggestedFilename()).toBe(`fogrecover-seed-42-r${plan.base_revision}.csv`);
  const csv = await readFile(await download.path(), "utf8");
  const [header, ...rows] = csv.trimEnd().split("\r\n").map((line) => line.split(","));
  expect(rows).toHaveLength(2);
  for (const [index, solver] of (["optimized", "greedy"] as const).entries()) {
    expect(rows[index]).toHaveLength(header.length);
    const exported = Object.fromEntries(header.map((key, column) => [key, rows[index][column]]));
    const { service_usage: _, ...metrics } = plan[solver].metrics;
    const expected = {
      data_mode: "SIMULATION", preset: "standard", seed: 42,
      snapshot_revision: plan.base_revision, plan_id: plan.plan_id, plan_status: status,
      ...plan.cost_policy, solver, ...metrics,
    };
    expect(exported).toEqual(Object.fromEntries(
      Object.entries(expected).map(([key, value]) => [key, String(value ?? "")]),
    ));
  }
}

test("cancels originals, compares live plans, approves and replans after a second disruption", async ({ page }) => {
  const { scenario_id, scenario_token } = await createScenario(page);
  const path = `/api/scenarios/${scenario_id}`;
  const headers = { "X-Scenario-Token": scenario_token };
  const read = async (): Promise<Scenario> => {
    const response = await page.request.get(path, { headers });
    expect(response.ok()).toBeTruthy();
    return response.json();
  };
  await expect(page.getByText("Simulation data", { exact: true })).toBeVisible();
  await expect(summary(page, "Recovery seats")).toContainText("270");
  await expect(page.getByRole("button", { name: "Generate recovery plan" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Export CSV" })).toHaveCount(0);
  await page.getByRole("button", { name: "Select original services" }).click();
  await page.getByRole("button", { name: "Review disruption" }).click();
  await expect(page.getByText("Cancel TR101, TR102 and reopen their active bookings.")).toBeVisible();
  await page.getByRole("button", { name: "Apply disruption" }).click();
  await expect(summary(page, "Affected")).toContainText("300");
  const firstResponse = page.waitForResponse((response) => response.url().endsWith(path + "/optimize"));
  await page.getByRole("button", { name: "Generate recovery plan" }).click();
  const firstPlan: Plan = await (await firstResponse).json();
  const first = page.getByRole("table", { name: "Solver comparison" });
  await expect(first.getByRole("row").filter({ has: page.getByRole("rowheader", { name: "Allocated", exact: true }) })).toContainText("270");
  await expect(first.getByRole("row").filter({ has: page.getByRole("rowheader", { name: "Allocated", exact: true }) })).toContainText("257");
  await verifyComparisonDownload(page, firstPlan, "PROPOSED");
  expect((await read()).revision).toBe(2);
  await page.getByRole("combobox", { name: "Outcome", exact: true }).selectOption("WAITLISTED");
  await expect(page.getByText(/Eligible seats allocated to other passengers/).first()).toBeVisible();
  await page.getByRole("button", { name: "Approve optimized plan" }).click();
  await expect(summary(page, "Reallocated")).toContainText("270");
  await expect(summary(page, "Waitlisted")).toContainText("30");
  await expect(page.getByText("Committed at revision 3")).toBeVisible();

  const before = await read();
  const target = before.services.find((service) => service.committed_recovery_count === 100);
  expect(target?.service_id).toBe("TR103");
  const retained = before.passengers.filter((p) => p.active_service_id && p.active_service_id !== target?.service_id);
  await page.getByRole("checkbox", { name: "TR103 Train" }).check();
  await page.getByRole("button", { name: "Review disruption" }).click();
  await page.getByRole("button", { name: "Apply disruption" }).click();
  await expect(summary(page, "Reallocated")).toContainText("170");
  await expect(summary(page, "Affected")).toContainText("100");
  const replanResponse = page.waitForResponse((response) => response.url().endsWith(path + "/optimize"));
  await page.getByRole("button", { name: "Generate new plan" }).click();
  const secondPlan: Plan = await (await replanResponse).json();
  await expect(page.getByText("170 bookings preserved")).toBeVisible();
  await expect(page.getByText("Snapshot revision 4", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Approve optimized plan" }).click();
  await expect(page.getByText("Committed at revision 5")).toBeVisible();
  await verifyComparisonDownload(page, secondPlan, "APPROVED");
  const after = await read();
  expect(after.revision).toBe(5);
  const retainedIds = new Set(retained.map((passenger) => passenger.passenger_id));
  expect(after.passengers.filter((passenger) => retainedIds.has(passenger.passenger_id))).toEqual(retained);
  await expect(page.locator("#activity li")).toHaveCount(4);
  await page.reload();
  await expect(summary(page, "Reallocated")).toContainText("170");
  await expect(page.locator("#activity li")).toHaveCount(4);
});

test("blocks a stale plan and shows the counterexample on a narrow screen", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { scenario_id, scenario_token } = await createScenario(page, "counterexample");
  await page.getByRole("button", { name: "Generate recovery plan" }).click();
  const comparison = page.getByRole("table", { name: "Solver comparison" });
  await expect(comparison).toBeVisible();
  const allocated = comparison.getByRole("row").filter({ has: page.getByRole("rowheader", { name: "Allocated", exact: true }) });
  await expect(allocated.getByRole("cell")).toHaveText(["2", "1"]);
  const scoreboard = page.getByRole("region", { name: "Recovery outcomes" });
  await expect(scoreboard).toContainText("Optimized seats2");
  await expect(scoreboard).toContainText("Greedy seats1");
  await expect(scoreboard).toContainText("Additional passengers seated+1");
  await expect(scoreboard.getByRole("listitem")).toHaveText([
    "P001 moves from A to B.", "P002 moves from the waitlist to A.",
  ]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);

  const external = await page.request.post(`/api/scenarios/${scenario_id}/disruptions`, {
    headers: { "X-Scenario-Token": scenario_token },
    data: {
      event_id: "parallel-change", expected_revision: 1,
      type: "CAPACITY_CHANGE", service_id: "A", new_capacity: 2,
    },
  });
  expect(external.ok()).toBeTruthy();
  await page.getByRole("button", { name: "Approve optimized plan" }).click();
  await expect(page.getByRole("alert")).toContainText("Scenario changed");
  await expect(page.getByText("Stale proposal")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve optimized plan" })).toBeDisabled();
  await page.getByRole("button", { name: "Generate new plan" }).click();
  await page.getByRole("button", { name: "Approve optimized plan" }).click();
  await expect(page.getByText("Committed at revision 3")).toBeVisible();
});

test("retries the same disruption when a committed response is lost", async ({ page }) => {
  await createScenario(page);
  const payloads: Disruption[] = [];
  await page.route("**/disruptions", async (route) => {
    payloads.push(route.request().postDataJSON());
    if (payloads.length === 1) {
      const response = await route.fetch();
      expect(response.ok()).toBeTruthy();
      await route.abort("connectionreset");
    } else {
      await route.continue();
    }
  });
  await page.getByLabel("Disruption type").selectOption("DELAY");
  await page.getByLabel("Service", { exact: true }).selectOption("TR101");
  await page.getByLabel("Delay (minutes)").fill("30");
  await page.getByRole("button", { name: "Review disruption" }).click();
  await page.getByRole("button", { name: "Apply disruption" }).click();
  await expect(page.getByRole("alert")).toContainText("Could not reach FogRecover");
  await page.getByRole("button", { name: "Retry disruption" }).click();
  await expect(page.getByRole("status")).toContainText("Disruption applied.");
  expect(payloads).toHaveLength(2);
  expect(payloads[1]).toEqual(payloads[0]);
  await expect(page.locator("#activity li")).toHaveCount(1);
  await expect(page.getByRole("row", { name: /TR101 Train/ })).toContainText("Delayed");
});

test("adds capacity without changing bookings, then recovers from delays and cancellation", async ({ page }) => {
  const { scenario_id, scenario_token } = await createScenario(page);
  const path = `/api/scenarios/${scenario_id}`;
  const headers = { "X-Scenario-Token": scenario_token };

  async function readScenario(): Promise<Scenario> {
    const response = await page.request.get(path, { headers });
    expect(response.ok()).toBeTruthy();
    return response.json();
  }

  async function applyDisruption(notice = "Disruption applied") {
    await page.getByRole("button", { name: "Review disruption" }).click();
    await page.getByRole("button", { name: "Apply disruption" }).click();
    await expect(page.getByRole("status")).toContainText(notice);
  }

  async function applyChange(type: "CAPACITY_CHANGE" | "DELAY", service: string, amount: number, notice?: string) {
    await page.getByLabel("Disruption type").selectOption(type);
    await page.getByLabel("Service", { exact: true }).selectOption(service);
    await page.locator("#amount").fill(String(amount));
    await applyDisruption(notice);
  }

  async function propose() {
    const response = page.waitForResponse((item) => item.url().endsWith(path + "/optimize"));
    await page.getByRole("button", { name: /Generate (new|recovery) plan/ }).click();
    const result = await response;
    expect(result.ok()).toBeTruthy();
    return await result.json() as Plan;
  }

  async function approve(revision: number) {
    await page.getByRole("button", { name: "Approve optimized plan" }).click();
    await expect(page.getByText(`Committed at revision ${revision}`)).toBeVisible();
    return readScenario();
  }

  await page.getByRole("button", { name: "Select original services" }).click();
  await applyDisruption();
  await expect(summary(page, "Affected").locator("strong")).toHaveText("300");
  await propose();
  const initial = await approve(3);
  expect(initial.summary.waitlisted_count).toBe(30);

  await propose();
  await applyChange("CAPACITY_CHANGE", "TR103", 130, "30 recovery seats added to TR103.");
  const feedback = page.getByRole("status");
  await expect(feedback).toContainText("Seat capacity changed from 100 to 130 seats.");
  await expect(feedback).toContainText("Generate and approve a new recovery plan");
  await expect(feedback).toContainText("Passengers may stay waitlisted");
  await expect(feedback.getByRole("link", { name: "Go to recovery plan" })).toHaveAttribute("href", "#recovery");
  await expect(summary(page, "Recovery seats").locator("strong")).toHaveText("30");
  await expect(summary(page, "Waitlisted").locator("strong")).toHaveText("30");
  await expect(page.getByText("Stale proposal")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve optimized plan" })).toBeDisabled();
  const expanded = await readScenario();
  expect(expanded.passengers).toEqual(initial.passengers);
  const recovery = await propose();
  expect(recovery.optimized.metrics.allocated_count).toBe(30);
  expect((await readScenario()).passengers).toEqual(initial.passengers);
  const filled = await approve(5);
  expect(filled.summary.reallocated_count).toBe(300);
  expect(filled.summary.waitlisted_count).toBe(0);

  await applyChange("DELAY", "TR103", 20);
  const slightlyDelayed = await readScenario();
  expect(slightlyDelayed.passengers).toEqual(filled.passengers);
  await applyChange("DELAY", "TR103", 40);
  await expect(summary(page, "Affected").locator("strong")).toHaveText("130");
  const delayed = await readScenario();
  expect(delayed.summary.waitlisted_count).toBe(0);
  expect(delayed.passengers.filter((p) => p.status === "AFFECTED").map((p) => p.passenger_id)).toEqual(
    filled.passengers.filter((p) => p.active_service_id === "TR103").map((p) => p.passenger_id),
  );
  const retained = filled.passengers.filter((p) => p.active_service_id !== "TR103");
  expect(delayed.passengers.filter((p) => p.status === "REALLOCATED")).toEqual(retained);

  const delayedPlan = await propose();
  expect(delayedPlan.optimized.metrics.preserved_booking_count).toBe(170);
  expect(delayedPlan.optimized.metrics.waitlisted_count).toBeGreaterThan(0);
  const recovered = await approve(8);
  expect(recovered.summary.waitlisted_count).toBe(delayedPlan.optimized.metrics.waitlisted_count);
  expect(recovered.summary.available_recovery_seats).toBeGreaterThan(0);

  const invalidCapacity = await page.request.post(path + "/disruptions", {
    headers,
    data: {
      event_id: "capacity-below-bookings", expected_revision: 8, type: "CAPACITY_CHANGE",
      service_id: "BS201", new_capacity: 0,
    },
  });
  expect(invalidCapacity.status()).toBe(422);
  expect((await invalidCapacity.json()).error.code).toBe("CAPACITY_BELOW_RESERVED");
  expect(await readScenario()).toEqual(recovered);

  await page.getByLabel("Disruption type").selectOption("CANCEL");
  await page.getByRole("checkbox", { name: "BS201 Bus" }).check();
  await applyDisruption();
  await expect(summary(page, "Affected").locator("strong")).toHaveText("80");
  const cancelled = await readScenario();
  expect(cancelled.summary.waitlisted_count).toBe(recovered.summary.waitlisted_count);
  const finalPlan = await propose();
  const stillBooked = recovered.passengers.filter((p) => p.active_service_id && p.active_service_id !== "BS201");
  expect(finalPlan.optimized.metrics.preserved_booking_count).toBe(stillBooked.length);
  const final = await approve(10);
  const kept = new Set(stillBooked.map((p) => p.passenger_id));
  expect(final.passengers.filter((p) => kept.has(p.passenger_id))).toEqual(stillBooked);
});

test("reports the original seat increase when a capacity response is lost and retried after refresh", async ({ page }) => {
  await createScenario(page, "counterexample");
  let responses = 0;
  await page.route("**/disruptions", async (route) => {
    if (responses++ === 0) {
      const committed = await route.fetch();
      expect(committed.ok()).toBeTruthy();
      await route.abort("connectionreset");
    } else {
      await route.continue();
    }
  });
  await page.getByLabel("Disruption type").selectOption("CAPACITY_CHANGE");
  await page.getByLabel("Service", { exact: true }).selectOption("A");
  await page.getByLabel("New total seat capacity").fill("2");
  await page.getByRole("button", { name: "Review disruption" }).click();
  await page.getByRole("button", { name: "Apply disruption" }).click();
  await expect(page.getByRole("alert")).toContainText("Could not reach FogRecover");
  await page.getByRole("button", { name: "Refresh" }).click();
  await expect(summary(page, "Recovery seats").locator("strong")).toHaveText("3");
  await page.getByRole("button", { name: "Retry disruption" }).click();
  await expect(page.getByRole("status")).toContainText("1 recovery seat added to A.");
  await expect(page.getByRole("status")).toContainText("Seat capacity changed from 1 to 2 seats.");
  await expect(page.locator("#activity li")).toHaveCount(1);
});

test("shows original and replacement passengers sharing a train's seats", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Passenger count").selectOption("50");
  await page.getByRole("button", { name: "Create scenario" }).click();
  const train = page.getByRole("row").filter({ has: page.getByRole("rowheader", { name: "TR102 Train" }) });
  await expect(train.getByRole("cell").nth(2)).toHaveText("25 / 25");

  await page.getByLabel("Disruption type").selectOption("CAPACITY_CHANGE");
  await page.getByLabel("Service", { exact: true }).selectOption("TR102");
  await page.getByLabel("New total seat capacity").fill("30");
  await page.getByRole("button", { name: "Review disruption" }).click();
  await page.getByRole("button", { name: "Apply disruption" }).click();
  await expect(train.getByRole("cell").nth(3)).toHaveText("5");

  await page.getByLabel("Disruption type").selectOption("DELAY");
  await page.getByLabel("Service", { exact: true }).selectOption("TR101");
  await page.getByLabel("Delay (minutes)").fill("60");
  await page.getByRole("button", { name: "Review disruption" }).click();
  await page.getByRole("button", { name: "Apply disruption" }).click();
  await expect(page.getByRole("status")).toContainText("25 bookings reopened.");
  await expect(summary(page, "Affected").locator("strong")).toHaveText("25");
  await page.getByRole("button", { name: "Generate recovery plan" }).click();
  await expect(train.getByRole("cell").nth(2)).toHaveText("25 / 30");
  await page.getByRole("button", { name: "Approve optimized plan" }).click();
  await expect(train.getByRole("cell").nth(2)).toHaveText("30 / 30");
  await expect(train.getByRole("cell").nth(3)).toHaveText("0");
  await expect(page.getByText("Committed at revision 4")).toBeVisible();
  await expect(page.locator("#activity li").filter({ hasText: "Service delay" })).toContainText("Revision 3");
  await expect(summary(page, "Reallocated").locator("strong")).toHaveText("25");
  await expect(summary(page, "Waitlisted").locator("strong")).toHaveText("0");
});

test("recovers Jaipur and Agra independently while keeping Chandigarh bookings", async ({ page }) => {
  const { scenario_id, scenario_token, scenario } = await createScenario(page, "fog_network");
  const path = `/api/scenarios/${scenario_id}`;
  const headers = { "X-Scenario-Token": scenario_token };
  const changers = scenario.passengers.filter((passenger) => passenger.original_service_id.startsWith("CHD-"));
  const chdIds = new Set(changers.map((passenger) => passenger.passenger_id));
  const inventory = page.getByRole("region", { name: "Service inventory" });
  for (const destination of ["Jaipur", "Agra", "Chandigarh"]) {
    await expect(inventory.getByText(`Delhi → ${destination}`, { exact: true })).toHaveCount(6);
  }

  for (const service of ["JAI-TR101", "JAI-TR102", "AGR-TR101", "AGR-TR102"]) {
    await page.getByRole("checkbox", { name: `${service} Train` }).check();
  }
  await page.getByRole("button", { name: "Review disruption" }).click();
  await page.getByRole("button", { name: "Apply disruption" }).click();
  await expect(summary(page, "Affected").locator("strong")).toHaveText("200");
  const comparisonResponse = page.waitForResponse((response) => response.url().endsWith(path + "/optimize"));
  await page.getByRole("button", { name: "Generate recovery plan" }).click();
  const plan: Plan = await (await comparisonResponse).json();
  expect(plan.optimized.metrics.allocated_count).toBe(178);
  const originalById = new Map(scenario.passengers.map((p) => [p.passenger_id, p.original_service_id]));
  for (const result of [plan.optimized, plan.greedy]) {
    for (const outcome of result.outcomes) {
      if (outcome.service_id) {
        expect(outcome.service_id.slice(0, 4)).toBe(originalById.get(outcome.passenger_id)?.slice(0, 4));
      }
    }
  }
  await page.getByRole("button", { name: "Approve optimized plan" }).click();
  await expect(summary(page, "Waitlisted").locator("strong")).toHaveText("22");

  await page.getByLabel("Disruption type").selectOption("CAPACITY_CHANGE");
  await page.getByLabel("Service", { exact: true }).selectOption("JAI-TR103");
  await page.getByLabel("New total seat capacity").fill("48");
  await page.getByRole("button", { name: "Review disruption" }).click();
  await page.getByRole("button", { name: "Apply disruption" }).click();
  await expect(page.getByRole("status")).toContainText("15 recovery seats added to JAI-TR103.");
  await page.getByRole("button", { name: "Generate new plan" }).click();
  await expect(page.getByText("278 bookings preserved")).toBeVisible();
  await page.getByRole("button", { name: "Approve optimized plan" }).click();
  await expect(page.getByText("Committed at revision 5")).toBeVisible();
  await expect(summary(page, "Reallocated").locator("strong")).toHaveText("189");
  await expect(summary(page, "Waitlisted").locator("strong")).toHaveText("11");
  const response = await page.request.get(path, { headers });
  expect(response.ok()).toBeTruthy();
  const final: Scenario = await response.json();
  expect(final.passengers.filter((passenger) => chdIds.has(passenger.passenger_id))).toEqual(changers);
  expect(final.passengers.filter((passenger) => passenger.status === "WAITLISTED").every(
    (passenger) => passenger.original_service_id.startsWith("AGR-"),
  )).toBeTruthy();
  console.log(`Fog network first plan: ${plan.optimized.metrics.allocated_count} optimized, ${plan.greedy.metrics.allocated_count} greedy.`);
});
