from collections import Counter, defaultdict, deque

from app.domain import Model
from app.optimization import Result


class MoveStep(Model):
    passenger_id: str
    from_service_id: str | None
    to_service_id: str


def seating_chain(greedy: Result, optimized: Result) -> tuple[MoveStep, ...]:
    """Find one chain that seats a passenger the greedy proposal left waiting."""
    if optimized.metrics.allocated_count <= greedy.metrics.allocated_count:
        return ()

    before = {row.passenger_id: row.service_id for row in greedy.outcomes}
    after = {row.passenger_id: row.service_id for row in optimized.outcomes}
    seat_gains = Counter(after.values())
    seat_gains.subtract(before.values())
    changes: dict[str | None, list[MoveStep]] = defaultdict(list)
    for passenger_id in sorted(before):
        source, target = before[passenger_id], after[passenger_id]
        if target is not None and source != target:
            changes[source].append(MoveStep(
                passenger_id=passenger_id, from_service_id=source, to_service_id=target,
            ))

    pending: deque[str | None] = deque([None])
    previous: dict[str, MoveStep] = {}
    while pending:
        for step in changes[pending.popleft()]:
            target = step.to_service_id
            if target in previous:
                continue
            previous[target] = step
            if seat_gains[target] > 0:
                # Work backwards from a spare seat so each move frees the next seat.
                chain = [step]
                while step.from_service_id is not None:
                    step = previous[step.from_service_id]
                    chain.append(step)
                return tuple(chain)
            pending.append(target)
    return ()
