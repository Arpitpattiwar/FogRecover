import { useEffect, useRef, useState } from "react";
import { api, ApiError, loadSession, storeSession } from "./api";
import type { CreateRequest, Disruption, DisruptionChange, EventPage, Plan, Scenario, Session } from "./api";

const emptyHistory: EventPage = { events: [], next_cursor: null };
const inaccessible = (error: unknown) => error instanceof ApiError && [401, 404].includes(error.status);
const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Something went wrong. Please retry.";
const isConflict = (error: unknown) => error instanceof ApiError && error.status === 409;
const canRetryDisruption = (error: unknown) => !(
  error instanceof ApiError && error.status > 0 && error.status < 500
);

type CapacityNotice = { serviceId: string; before: number; after: number };
type DisruptionAttempt = { request: Disruption; previousCapacity: number | undefined };

export function useDashboard() {
  const [restoredSession] = useState(loadSession);
  const [session, setSession] = useState<Session | null>(restoredSession);
  const [scenario, setScenario] = useState<Scenario | null>(null);
  const [history, setHistory] = useState<EventPage>(emptyHistory);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [retry, setRetry] = useState<DisruptionAttempt | null>(null);
  const [notice, setNotice] = useState<string | CapacityNotice>("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(restoredSession ? "Loading scenario" : "");
  const [needsRefresh, setNeedsRefresh] = useState(false);
  const busy = useRef(Boolean(restoredSession));

  function clearScenario() {
    storeSession(null);
    setSession(null);
    setScenario(null);
    setHistory(emptyHistory);
    setPlan(null);
    setRetry(null);
    setNeedsRefresh(false);
  }

  async function refresh(token: Session, active = () => true) {
    const current = await api.scenario(token);
    if (!active()) return;
    setScenario(current);
    setNeedsRefresh(false);
    const activity = await api.events(token);
    if (active()) setHistory(activity);
  }

  useEffect(() => {
    if (!restoredSession) return;
    let active = true;
    void refresh(restoredSession, () => active).catch((cause: unknown) => {
      if (!active) return;
      if (inaccessible(cause)) {
        clearScenario();
        setError("The previous scenario is unavailable. Create a fresh simulation.");
      } else {
        setError(errorMessage(cause));
      }
    }).finally(() => {
      if (active) {
        busy.current = false;
        setPending("");
      }
    });
    return () => { active = false; };
  }, [restoredSession]);

  async function run(label: string, work: () => Promise<void>) {
    if (busy.current) return false;
    busy.current = true;
    setPending(label);
    setError("");
    setNotice("");
    try {
      await work();
      return true;
    } catch (cause) {
      setError(errorMessage(cause));
      return false;
    } finally {
      busy.current = false;
      setPending("");
    }
  }

  async function updateAfterWrite(token: Session) {
    setNeedsRefresh(true);
    await refresh(token);
  }

  async function refreshAfterConflict(token: Session, cause: unknown) {
    if (!isConflict(cause)) return;
    try {
      await updateAfterWrite(token);
    } catch {
      // Keep the original conflict message and let the operator refresh again.
    }
  }

  return {
    scenario, history, plan, retry: retry?.request ?? null, notice, error, pending, needsRefresh,
    canRefresh: session !== null,
    create: (body: CreateRequest) => run("Creating scenario", async () => {
      const { scenario: created, scenario_id, scenario_token } = await api.create(body);
      const nextSession = { scenario_id, scenario_token };
      storeSession(nextSession);
      setSession(nextSession);
      setScenario(created);
      setHistory(emptyHistory);
      setPlan(null);
      setRetry(null);
      setNeedsRefresh(false);
      setNotice("Scenario created.");
    }),
    refresh: () => run("Refreshing scenario", async () => {
      if (!session) return;
      try {
        await refresh(session);
      } catch (cause) {
        if (inaccessible(cause)) {
          clearScenario();
          throw new Error("This scenario is unavailable. Create a fresh simulation.");
        }
        throw cause;
      }
      setNotice("Scenario refreshed.");
    }),
    loadMore: () => run("Loading events", async () => {
      if (!session || !history.next_cursor) return;
      const page = await api.events(session, history.next_cursor);
      setHistory({ events: [...history.events, ...page.events], next_cursor: page.next_cursor });
    }),
    disrupt: (change?: DisruptionChange) => run("Applying disruption", async () => {
      if (!session || !scenario) return;
      const attempt = retry ?? (change && {
        request: { ...change, event_id: crypto.randomUUID(), expected_revision: scenario.revision },
        previousCapacity: change.type === "CAPACITY_CHANGE"
          ? scenario.services.find((service) => service.service_id === change.service_id)?.seat_capacity
          : undefined,
      });
      if (!attempt) return;
      const { request, previousCapacity } = attempt;
      let result;
      try {
        result = await api.disrupt(session, request);
      } catch (cause) {
        setRetry(canRetryDisruption(cause) ? attempt : null);
        await refreshAfterConflict(session, cause);
        throw cause;
      }
      setRetry(null);
      if (request.type === "CAPACITY_CHANGE" && previousCapacity !== undefined) {
        setNotice({ serviceId: request.service_id, before: previousCapacity, after: request.new_capacity });
      } else {
        setNotice(`Disruption applied. ${result.invalidated_count} bookings reopened.`);
      }
      await updateAfterWrite(session);
    }),
    optimize: () => run("Generating plan", async () => {
      if (!session || !scenario) return;
      try {
        setPlan(await api.optimize(session, scenario.revision));
      } catch (cause) {
        await refreshAfterConflict(session, cause);
        throw cause;
      }
      setNotice("Recovery plan ready for review.");
    }),
    approve: () => run("Approving plan", async () => {
      if (!session || !plan || plan.status !== "PROPOSED") return;
      let result;
      try {
        result = await api.approve(session, plan.plan_id);
      } catch (cause) {
        await refreshAfterConflict(session, cause);
        throw cause;
      }
      setPlan({ ...plan, status: "APPROVED", approved_revision: result.approved_revision });
      setNotice(`Plan approved. ${result.allocated_count} passengers reallocated and ${result.waitlisted_count} waitlisted.`);
      await updateAfterWrite(session);
    }),
  };
}
