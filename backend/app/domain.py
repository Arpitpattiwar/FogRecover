from collections import Counter
from datetime import timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Revision = Annotated[int, Field(strict=True, ge=1)]
Seats = Annotated[int, Field(strict=True, ge=0, le=300)]
Fare = Annotated[int, Field(strict=True, ge=0, le=100_000)]
DelayLimit = Annotated[int, Field(strict=True, ge=0, le=10_080)]
DelayTrigger = Annotated[int, Field(strict=True, ge=1, le=1440)]
Seed = Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)]
Weight = Annotated[int, Field(strict=True, ge=0, le=100)]
Mode = Literal["TRAIN", "BUS"]
Preset = Literal["standard", "counterexample", "fog_network"]
PassengerStatus = Literal["ORIGINAL", "AFFECTED", "WAITLISTED", "REALLOCATED"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")


class CostPolicy(Model):
    delay_weight: Weight = 1
    fare_weight: Weight = 1
    preference_penalty: Weight = 30


class Passenger(Model):
    passenger_id: Identifier
    origin: Identifier
    destination: Identifier
    original_service_id: Identifier
    original_arrival_time: AwareDatetime
    available_from: AwareDatetime
    max_extra_fare: Fare
    max_extra_delay_minutes: DelayLimit | None
    preferred_mode: Mode | Literal["ANY"]
    accessibility_required: bool
    status: PassengerStatus
    active_service_id: Identifier | None
    assignment_reference_arrival: AwareDatetime | None

    @model_validator(mode="after")
    def validate_booking(self):
        has_booking = self.status in ("ORIGINAL", "REALLOCATED")
        if (self.active_service_id is not None) != has_booking or (
            (self.assignment_reference_arrival is not None) != has_booking
        ):
            raise ValueError("Active booking fields must match passenger status")
        if self.origin == self.destination:
            raise ValueError("Passenger route must have different endpoints")
        return self


class Service(Model):
    service_id: Identifier
    kind: Literal["ORIGINAL", "RECOVERY"]
    transport_mode: Mode
    origin: Identifier
    destination: Identifier
    departure_time: AwareDatetime
    arrival_time: AwareDatetime
    original_departure_time: AwareDatetime
    original_arrival_time: AwareDatetime
    seat_capacity: Seats
    recovery_seat_capacity: Seats
    additional_fare: Fare
    accessible: bool
    status: Literal["SCHEDULED", "DELAYED", "CANCELLED"]

    @model_validator(mode="after")
    def validate_service(self):
        if self.origin == self.destination:
            raise ValueError("Service route must have different endpoints")
        for departure, arrival in (
            (self.departure_time, self.arrival_time),
            (self.original_departure_time, self.original_arrival_time),
        ):
            if not timedelta(0) < arrival - departure <= timedelta(days=7):
                raise ValueError("Service travel time must be positive and at most seven days")
        return self


def added_delay_minutes(passenger: Passenger, service: Service) -> int:
    delay = service.arrival_time - passenger.original_arrival_time
    return max(0, -(-delay // timedelta(minutes=1)))


def meets_booking_constraints(passenger: Passenger, service: Service) -> bool:
    return (
        (passenger.origin, passenger.destination) == (service.origin, service.destination)
        and service.departure_time >= passenger.available_from
        and service.additional_fare <= passenger.max_extra_fare
        and (service.accessible or not passenger.accessibility_required)
        and (
            passenger.max_extra_delay_minutes is None
            or added_delay_minutes(passenger, service) <= passenger.max_extra_delay_minutes
        )
    )


class Snapshot(Model):
    preset: Preset
    seed: Seed
    simulation_now: AwareDatetime
    delay_trigger_minutes: DelayTrigger = 60
    cost_policy: CostPolicy = Field(default_factory=CostPolicy)
    passengers: Annotated[tuple[Passenger, ...], Field(max_length=300)]
    services: Annotated[tuple[Service, ...], Field(max_length=60)]

    @model_validator(mode="before")
    @classmethod
    def load_legacy_capacity(cls, data):
        if not isinstance(data, dict) or not isinstance(data.get("services"), (tuple, list)):
            return data
        legacy = any(isinstance(service, dict) and "seat_capacity" not in service for service in data["services"])
        if not legacy or not isinstance(data.get("passengers"), (tuple, list)):
            return data
        # Old original services tracked bookings but exposed no additional seats.
        booked = Counter(
            passenger.active_service_id if isinstance(passenger, Passenger) else passenger.get("active_service_id")
            for passenger in data["passengers"] if isinstance(passenger, (dict, Passenger))
        )
        services = []
        for service in data["services"]:
            if isinstance(service, dict) and "seat_capacity" not in service:
                capacity = booked[service.get("service_id")] if service.get("kind") == "ORIGINAL" else service.get("recovery_seat_capacity")
                service = {**service, "seat_capacity": capacity}
            services.append(service)
        return {**data, "services": services}

    @model_validator(mode="after")
    def validate_snapshot(self):
        services = {service.service_id: service for service in self.services}
        if len(services) != len(self.services):
            raise ValueError("Duplicate service ID")
        if len({p.passenger_id for p in self.passengers}) != len(self.passengers):
            raise ValueError("Duplicate passenger ID")
        reserved = active_bookings(self.passengers)
        for service in self.services:
            if reserved[service.service_id] > service.seat_capacity:
                raise ValueError("Active bookings exceed seat capacity")
        for passenger in self.passengers:
            original = services.get(passenger.original_service_id)
            if (
                original is None
                or (original.origin, original.destination) != (passenger.origin, passenger.destination)
                or original.original_arrival_time != passenger.original_arrival_time
            ):
                raise ValueError("Invalid original service reference")
            if passenger.active_service_id is None:
                continue
            active = services.get(passenger.active_service_id)
            if active is None or active.status == "CANCELLED":
                raise ValueError("Invalid active service reference")
            if passenger.status == "ORIGINAL" and active != original:
                raise ValueError("Original booking must point to the original service")
            if not meets_booking_constraints(passenger, active):
                raise ValueError("Active booking violates passenger constraints")
        return self


def active_bookings(passengers: tuple[Passenger, ...]) -> Counter[str]:
    return Counter(p.active_service_id for p in passengers if p.active_service_id is not None)


def recovery_reservations(passengers: tuple[Passenger, ...]) -> Counter[str]:
    return Counter(
        p.active_service_id for p in passengers
        if p.status == "REALLOCATED" and p.active_service_id is not None
    )


def can_disrupt(service: Service, snapshot: Snapshot) -> bool:
    return service.status != "CANCELLED" and service.departure_time > snapshot.simulation_now
