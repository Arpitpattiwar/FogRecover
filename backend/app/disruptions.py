from datetime import timedelta
from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.domain import (
    DelayTrigger, Identifier, Model, Revision, Seats, Snapshot, active_bookings, can_disrupt,
    meets_booking_constraints,
)


class ProblemError(Exception):
    def __init__(self, status: int, code: str, message: str, **details):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details


class EventRequest(Model):
    event_id: Identifier
    expected_revision: Revision

    @field_validator("event_id")
    @classmethod
    def reject_reserved_ids(cls, value: str) -> str:
        if value.startswith("approve:"):
            raise ValueError("The event ID uses a reserved prefix")
        return value


class Cancel(EventRequest):
    type: Literal["CANCEL"]
    service_ids: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=60)]

    @field_validator("service_ids")
    @classmethod
    def normalize_service_ids(cls, ids):
        if len(set(ids)) != len(ids):
            raise ValueError("Cancellation service IDs must be distinct")
        return tuple(sorted(ids))


class Delay(EventRequest):
    type: Literal["DELAY"]
    service_id: Identifier
    delay_minutes: DelayTrigger


class CapacityChange(EventRequest):
    type: Literal["CAPACITY_CHANGE"]
    service_id: Identifier
    new_capacity: Seats


Disruption = Annotated[Cancel | Delay | CapacityChange, Field(discriminator="type")]


def apply_disruption(snapshot: Snapshot, request: Disruption):
    ids = request.service_ids if isinstance(request, Cancel) else (request.service_id,)
    services = {service.service_id: service for service in snapshot.services}
    for sid in ids:
        if sid not in services or not can_disrupt(services[sid], snapshot):
            raise ProblemError(422, "INVALID_DISRUPTION", f"Service {sid} cannot be disrupted")
    for sid in ids:
        service = services[sid]
        if isinstance(request, Cancel):
            update = {"status": "CANCELLED"}
        elif isinstance(request, Delay):
            increment = timedelta(minutes=request.delay_minutes)
            if service.arrival_time - service.original_arrival_time + increment > timedelta(days=7):
                raise ProblemError(422, "INVALID_DISRUPTION", "Cumulative delay exceeds seven days")
            update = {
                "status": "DELAYED", "departure_time": service.departure_time + increment,
                "arrival_time": service.arrival_time + increment,
            }
        else:
            if request.new_capacity < active_bookings(snapshot.passengers)[sid]:
                raise ProblemError(422, "CAPACITY_BELOW_RESERVED", "Capacity is below committed bookings")
            update = {"seat_capacity": request.new_capacity}
            if service.kind == "RECOVERY":
                update["recovery_seat_capacity"] = request.new_capacity
        services[sid] = service.model_copy(update=update)

    passengers = []
    invalidated = []
    for passenger in snapshot.passengers:
        sid = passenger.active_service_id
        if sid in ids and not isinstance(request, CapacityChange):
            service = services[sid]
            reference = passenger.assignment_reference_arrival
            threshold = timedelta(minutes=snapshot.delay_trigger_minutes)
            if service.status == "CANCELLED" or (
                reference is not None and service.arrival_time - reference >= threshold
            ) or not meets_booking_constraints(passenger, service):
                invalidated.append(passenger.passenger_id)
                passenger = passenger.model_copy(update={
                    "status": "AFFECTED", "active_service_id": None,
                    "assignment_reference_arrival": None,
                })
        passengers.append(passenger)
    updated = Snapshot.model_validate(snapshot.model_copy(update={
        "services": tuple(services.values()), "passengers": tuple(passengers),
    }))
    return updated, ids, tuple(sorted(invalidated))
