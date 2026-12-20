import { useState } from "react";
import type { FormEvent } from "react";
import { ArrowRight, Check, CircleAlert, FlaskConical, RadioTower } from "lucide-react";
import type { CreateRequest, Disruption, DisruptionChange, Preset, Scenario } from "./api";
import { presetLabels } from "./api";

export function ScenarioForm({ active, disabled, create }: {
  active: boolean;
  disabled: boolean;
  create: (request: CreateRequest) => void;
}) {
  const [preset, setPreset] = useState<Preset>("standard");
  const [count, setCount] = useState(300);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    create({
      preset,
      passenger_count: preset === "counterexample" ? 2 : count,
      seed: Number(data.get("seed")),
      delay_trigger_minutes: Number(data.get("threshold")),
    });
  }

  return (
    <form onSubmit={submit} className="workspace-form">
      <fieldset disabled={disabled}>
        <label htmlFor="preset">Scenario preset</label>
        <select id="preset" value={preset} onChange={(event) => setPreset(event.target.value as Preset)}>
          {Object.entries(presetLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        {preset !== "counterexample" && (
          <div className="field">
            <label htmlFor="count">Passenger count</label>
            <select id="count" value={count} onChange={(event) => setCount(Number(event.target.value))}>
              {[50, 100, 300].map((size) => <option key={size}>{size}</option>)}
            </select>
          </div>
        )}
        <div className="field-grid">
          <div className="field">
            <label htmlFor="seed">Seed</label>
            <input id="seed" name="seed" type="number" min={0} max={4294967295} defaultValue={42} required />
          </div>
          <div className="field">
            <label htmlFor="threshold">Delay trigger (min)</label>
            <input id="threshold" name="threshold" type="number" min={1} max={1440} defaultValue={60} required />
          </div>
        </div>
        <button className="button primary form-submit" type="submit">
          <FlaskConical size={16} /> {active ? "Start fresh scenario" : "Create scenario"} <ArrowRight size={16} />
        </button>
      </fieldset>
    </form>
  );
}

export function DisruptionForm({ scenario, disabled, retry, apply }: {
  scenario: Scenario;
  disabled: boolean;
  retry: Disruption | null;
  apply: (change?: DisruptionChange) => void;
}) {
  const [type, setType] = useState<DisruptionChange["type"]>("CANCEL");
  const [selected, setSelected] = useState<string[]>([]);
  const [target, setTarget] = useState("");
  const [review, setReview] = useState<{ revision: number; change: DisruptionChange } | null>(null);
  const candidates = scenario.services.filter((service) => service.can_disrupt);
  const originalIds = new Set(scenario.passengers.map((passenger) => passenger.original_service_id));
  const originals = candidates.filter((service) => originalIds.has(service.service_id));
  const cancellationIds = candidates.filter((service) => selected.includes(service.service_id)).map((service) => service.service_id);
  const service = candidates.find((item) => item.service_id === target);
  const confirmation = review?.revision === scenario.revision ? review.change : null;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = Number(new FormData(event.currentTarget).get("amount"));
    let change: DisruptionChange;
    if (type === "CANCEL") {
      if (!cancellationIds.length) return;
      change = { type, service_ids: cancellationIds };
    } else {
      if (!service) return;
      change = type === "DELAY"
        ? { type, service_id: service.service_id, delay_minutes: value }
        : { type, service_id: service.service_id, new_capacity: value };
    }
    setReview({ revision: scenario.revision, change });
  }

  function toggle(id: string) {
    setSelected((previous) => previous.includes(id)
      ? previous.filter((value) => value !== id) : [...previous, id]);
  }

  if (retry) {
    return (
      <div className="panel-body">
        <p className="form-hint">The previous disruption was interrupted. Retry the same request to confirm its result.</p>
        <button type="button" className="button primary form-submit" disabled={disabled} onClick={() => apply()}>
          Retry disruption <ArrowRight size={16} />
        </button>
      </div>
    );
  }

  if (confirmation) {
    const text = confirmation.type === "CANCEL"
      ? `Cancel ${confirmation.service_ids.join(", ")} and reopen their active bookings.`
      : confirmation.type === "DELAY"
        ? `Delay ${confirmation.service_id} by ${confirmation.delay_minutes} minutes.`
        : `Set ${confirmation.service_id} total capacity to ${confirmation.new_capacity} seats.`;
    return (
      <div className="panel-body">
        <div className="info-box confirm-box"><CircleAlert size={19} /><div><strong>Confirm disruption</strong><p>{text}</p></div></div>
        <div className="form-actions">
          <button type="button" className="button secondary" disabled={disabled} onClick={() => setReview(null)}>Back</button>
          <button type="button" className="button primary" disabled={disabled} onClick={() => {
            setReview(null);
            setSelected([]);
            setTarget("");
            apply(confirmation);
          }}><Check size={16} /> Apply disruption</button>
        </div>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="workspace-form">
      <fieldset disabled={disabled}>
        <label htmlFor="disruption">Disruption type</label>
        <select id="disruption" value={type} onChange={(event) => {
          setType(event.target.value as DisruptionChange["type"]);
          setTarget("");
        }}>
          <option value="CANCEL">Cancel service</option>
          <option value="DELAY">Delay service</option>
          <option value="CAPACITY_CHANGE">Change seat capacity</option>
        </select>
        {type === "CANCEL" ? (
          <fieldset className="service-picker">
            <legend>Services to cancel</legend>
            {originals.length > 1 && (
              <button type="button" className="text-button picker-shortcut" onClick={() => {
                const ids = originals.map((item) => item.service_id);
                setSelected((previous) => [...new Set([...previous, ...ids])]);
              }}>Select original services</button>
            )}
            {candidates.map((item) => (
              <label className="service-choice" key={item.service_id}>
                <input type="checkbox" checked={selected.includes(item.service_id)} onChange={() => toggle(item.service_id)} />
                <span>{item.service_id}</span>
                <small>{item.transport_mode === "TRAIN" ? "Train" : "Bus"}</small>
              </label>
            ))}
          </fieldset>
        ) : (
          <>
            <div className="field">
              <label htmlFor="target-service">Service</label>
              <select id="target-service" value={service?.service_id ?? ""} onChange={(event) => setTarget(event.target.value)} required>
                <option value="" disabled>Choose a service</option>
                {candidates.map((item) => <option key={item.service_id}>{item.service_id}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="amount">{type === "DELAY" ? "Delay (minutes)" : "New total seat capacity"}</label>
              <input
                key={`${type}-${service?.service_id}`}
                id="amount" name="amount" type="number" required
                min={type === "DELAY" ? 1 : (service?.booked_count ?? 0)}
                max={type === "DELAY" ? 1440 : 300}
                defaultValue={type === "DELAY" ? 90 : service?.seat_capacity}
              />
            </div>
          </>
        )}
        {!candidates.length && <p className="form-hint">No services are available for this change.</p>}
        <button className="button primary form-submit" type="submit" disabled={type === "CANCEL" ? !cancellationIds.length : !service}>
          <RadioTower size={16} /> Review disruption <ArrowRight size={16} />
        </button>
      </fieldset>
    </form>
  );
}
