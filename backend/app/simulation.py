import json
from datetime import datetime, timedelta
from pathlib import Path
from random import Random
from typing import Annotated

from pydantic import Field, model_validator

from app.domain import DelayTrigger, Model, Passenger, Preset, Seed, Service, Snapshot

SIMULATION_NOW = datetime.fromisoformat("2026-12-18T09:00:00+05:30")
ORIGINAL_IDS = ("TR101", "TR102")
FIXTURE = Path(__file__).resolve().parents[2] / "examples" / "counterexample.json"
FOG_CORRIDORS = (
    ("JAI-", "Jaipur", 0),
    ("AGR-", "Agra", -35),
    ("CHD-", "Chandigarh", 25),
)


class CreateScenario(Model):
    preset: Preset = "standard"
    passenger_count: Annotated[int, Field(strict=True, ge=1, le=300)] | None = None
    seed: Seed = 42
    delay_trigger_minutes: DelayTrigger = 60

    @model_validator(mode="before")
    @classmethod
    def validate_count(cls, data):
        if isinstance(data, dict) and "passenger_count" in data and data["passenger_count"] is None:
            raise ValueError("Passenger count must be an integer when provided")
        return data

    @model_validator(mode="after")
    def validate_preset(self):
        if self.preset == "counterexample" and self.passenger_count not in (None, 2):
            raise ValueError("The counterexample uses two passengers")
        return self


def build_corridor(
    random: Random, count: int, first_passenger: int, prefix: str,
    destination: str, arrival_offset: int,
) -> tuple[list[Passenger], tuple[Service, ...]]:
    route = {"origin": "Delhi", "destination": destination}

    def service(service_id, kind, mode, departure, arrival, seats=0, fare=0, accessible=True):
        departure_time = SIMULATION_NOW + timedelta(minutes=departure)
        arrival_time = SIMULATION_NOW + timedelta(minutes=arrival + arrival_offset)
        return Service(
            service_id=prefix + service_id, kind=kind, transport_mode=mode, **route,
            departure_time=departure_time, arrival_time=arrival_time,
            original_departure_time=departure_time, original_arrival_time=arrival_time,
            seat_capacity=seats, recovery_seat_capacity=seats if kind == "RECOVERY" else 0,
            additional_fare=fare,
            accessible=accessible, status="SCHEDULED",
        )

    originals = (
        service(ORIGINAL_IDS[0], "ORIGINAL", "TRAIN", 45, 170, (count + 1) // 2),
        service(ORIGINAL_IDS[1], "ORIGINAL", "TRAIN", 60, 180, count // 2),
    )
    recovery = (
        service("TR103", "RECOVERY", "TRAIN", 85, 220, count * 100 // 300, 0),
        service("BS201", "RECOVERY", "BUS", 95, 255, count * 80 // 300, 100),
        service("TR104", "RECOVERY", "TRAIN", 120, 265, count * 60 // 300, 170),
        service("BS202", "RECOVERY", "BUS", 140, 320, (count * 30 + 299) // 300, 60, False),
    )
    passengers = []
    for index in range(count):
        original = originals[index % 2]
        passengers.append(Passenger(
            passenger_id=f"P{first_passenger + index:03}", **route, original_service_id=original.service_id,
            original_arrival_time=original.arrival_time,
            available_from=SIMULATION_NOW + timedelta(minutes=random.randrange(0, 46)),
            max_extra_fare=random.choice((0, 100, 175, 250, 400, 500)),
            max_extra_delay_minutes=random.choice((90, 180, 240, None, None)),
            preferred_mode=random.choice(("TRAIN", "BUS", "ANY", "ANY")),
            accessibility_required=random.random() < 0.12, status="ORIGINAL",
            active_service_id=original.service_id, assignment_reference_arrival=original.arrival_time,
        ))
    return passengers, originals + recovery


def create_snapshot(request: CreateScenario) -> Snapshot:
    if request.preset == "counterexample":
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        del payload["expected"]
        payload.update(seed=request.seed, delay_trigger_minutes=request.delay_trigger_minutes)
        return Snapshot.model_validate(payload)

    count = request.passenger_count or 300
    random = Random(request.seed)
    passengers = []
    services = []
    corridors = FOG_CORRIDORS if request.preset == "fog_network" else (("", "Jaipur", 0),)
    per_corridor, extra = divmod(count, len(corridors))
    for index, (prefix, destination, arrival_offset) in enumerate(corridors):
        group, inventory = build_corridor(
            random, per_corridor + (index < extra), len(passengers) + 1, prefix,
            destination, arrival_offset,
        )
        passengers.extend(group)
        services.extend(inventory)
    return Snapshot(
        preset=request.preset, seed=request.seed, simulation_now=SIMULATION_NOW,
        delay_trigger_minutes=request.delay_trigger_minutes,
        passengers=tuple(passengers), services=tuple(services),
    )
