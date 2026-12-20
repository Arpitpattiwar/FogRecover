from collections import Counter
from datetime import UTC, datetime
from typing import Annotated

from fastapi import FastAPI, Header, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.config import configured_repository
from app.disruptions import Disruption, ProblemError
from app.explanation import seating_chain
from app.domain import (
    CostPolicy, Model, Revision, Service, Snapshot, active_bookings, can_disrupt, recovery_reservations,
)
from app.optimization import Metrics, Result, SolverFailure, compare
from app.recovery import Approval, AuditEvent, DisruptionResult, Plan, PlanComparison, PlanView
from app.repository import MemoryRepository, Repository, check_revision, new_id
from app.simulation import CreateScenario, create_snapshot

Token = Annotated[str | None, Header(alias="X-Scenario-Token", max_length=256)]


class ServiceView(Service):
    booked_count: int
    open_seat_count: int
    committed_recovery_count: int
    remaining_recovery_seats: int
    can_disrupt: bool
    available_for_recovery: bool


class Summary(Model):
    total_passengers: int
    original_count: int
    affected_count: int
    waitlisted_count: int
    reallocated_count: int
    action_required_count: int
    cancelled_services: int
    available_recovery_seats: int


class ScenarioView(Snapshot):
    scenario_id: str
    revision: Revision
    data_mode: str = "SIMULATION"
    services: tuple[ServiceView, ...]
    summary: Summary


class Created(Model):
    scenario_id: str
    scenario_token: str
    scenario: ScenarioView


class RevisionRequest(Model):
    expected_revision: Revision


class ApproveRequest(Model):
    pass


class Benchmark(Model):
    base_revision: Revision
    preset: str
    seed: int
    cost_policy: CostPolicy
    optimized: Metrics
    greedy: Metrics


class HistoryPage(Model):
    events: tuple[AuditEvent, ...]
    next_cursor: str | None


def scenario_view(scenario_id: str, revision: int, snapshot: Snapshot) -> ScenarioView:
    counts = Counter(p.status for p in snapshot.passengers)
    reserved = active_bookings(snapshot.passengers)
    replacements = recovery_reservations(snapshot.passengers)
    services = []
    for service in snapshot.services:
        committed = reserved[service.service_id]
        open_service = can_disrupt(service, snapshot)
        remaining = service.seat_capacity - committed if open_service else 0
        services.append(ServiceView(
            **service.model_dump(), can_disrupt=open_service, committed_recovery_count=replacements[service.service_id],
            booked_count=committed, open_seat_count=remaining,
            remaining_recovery_seats=remaining,
            available_for_recovery=remaining > 0,
        ))
    return ScenarioView(
        **snapshot.model_dump(exclude={"services"}), scenario_id=scenario_id, revision=revision,
        services=tuple(services), summary=Summary(
            total_passengers=len(snapshot.passengers), original_count=counts["ORIGINAL"],
            affected_count=counts["AFFECTED"], waitlisted_count=counts["WAITLISTED"],
            reallocated_count=counts["REALLOCATED"],
            action_required_count=counts["AFFECTED"] + counts["WAITLISTED"],
            cancelled_services=sum(service.status == "CANCELLED" for service in services),
            available_recovery_seats=sum(service.remaining_recovery_seats for service in services),
        ),
    )


def create_app(repository: Repository | None = None) -> FastAPI:
    repo = repository if repository is not None else MemoryRepository()
    app = FastAPI(title="FogRecover", version="1.0")
    prefix = "/api/scenarios/{scenario_id}"

    @app.middleware("http")
    async def disable_caching(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ProblemError)
    async def problem_error(_request, error):
        return JSONResponse(status_code=error.status, content={
            "error": {"code": error.code, "message": str(error), "details": error.details},
        })

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, error):
        return JSONResponse(status_code=422, content={"error": {
            "code": "VALIDATION_ERROR", "message": "Check the request fields and try again.",
            "details": {"fields": [
                {"location": item["loc"], "message": item["msg"]} for item in error.errors()
            ]},
        }})

    @app.exception_handler(SolverFailure)
    async def solver_error(_request, _error):
        return JSONResponse(status_code=503, content={"error": {
            "code": "SOLVER_FAILURE", "message": "The optimizer could not complete this plan.",
            "details": {},
        }})

    @app.get("/health")
    def health() -> dict[str, str]:
        repo.check_ready()
        return {"status": "ok", "repository_mode": repo.mode}

    @app.post("/api/scenarios", status_code=201)
    def create(request: CreateScenario) -> Created:
        snapshot = create_snapshot(request)
        scenario_id, token = repo.create(snapshot)
        return Created(
            scenario_id=scenario_id, scenario_token=token,
            scenario=scenario_view(scenario_id, 1, snapshot),
        )

    @app.get(prefix)
    def get(scenario_id: str, token: Token = None) -> ScenarioView:
        revision, snapshot = repo.read(scenario_id, token)
        return scenario_view(scenario_id, revision, snapshot)

    @app.post(prefix + "/disruptions")
    def disrupt(scenario_id: str, request: Disruption, token: Token = None) -> DisruptionResult:
        return repo.disrupt(scenario_id, token, request)

    def solve(
        scenario_id: str, token: str | None, request: RevisionRequest,
    ) -> tuple[int, Snapshot, Result, Result]:
        revision, snapshot = repo.read(scenario_id, token)
        check_revision(revision, request.expected_revision)
        optimized, greedy = compare(snapshot)
        return revision, snapshot, optimized, greedy

    @app.post(prefix + "/optimize")
    def optimize(scenario_id: str, request: RevisionRequest, token: Token = None) -> PlanComparison:
        revision, snapshot, optimized, greedy = solve(scenario_id, token, request)
        plan = Plan(
            inventory_version=2,
            scenario_id=scenario_id, plan_id=new_id("plan_"), base_revision=revision,
            created_at=datetime.now(UTC), cost_policy=snapshot.cost_policy,
            optimized=optimized, greedy=greedy,
        )
        repo.save_plan(scenario_id, token, plan)
        return PlanComparison(**plan.model_dump(), seating_chain=seating_chain(greedy, optimized))

    @app.post(prefix + "/benchmark")
    def benchmark(scenario_id: str, request: RevisionRequest, token: Token = None) -> Benchmark:
        revision, snapshot, optimized, greedy = solve(scenario_id, token, request)
        return Benchmark(
            base_revision=revision, preset=snapshot.preset, seed=snapshot.seed,
            cost_policy=snapshot.cost_policy, optimized=optimized.metrics, greedy=greedy.metrics,
        )

    @app.get(prefix + "/plans/{plan_id}")
    def get_plan(scenario_id: str, plan_id: str, token: Token = None) -> PlanView:
        revision, plan = repo.read_plan(scenario_id, token, plan_id)
        return PlanView(
            **plan.model_dump(), is_stale=plan.status == "PROPOSED" and plan.base_revision != revision,
            seating_chain=seating_chain(plan.greedy, plan.optimized),
        )

    @app.post(prefix + "/plans/{plan_id}/approve")
    def approve(scenario_id: str, plan_id: str, request: ApproveRequest, token: Token = None) -> Approval:
        return repo.approve(scenario_id, token, plan_id)

    @app.get(prefix + "/events")
    def events(
        scenario_id: str, token: Token = None, limit: Annotated[int, Query(ge=1, le=100)] = 100,
        cursor: Annotated[str | None, Query(pattern=r"^r[0-9]{1,16}$")] = None,
    ) -> HistoryPage:
        after = int(cursor[1:]) if cursor else 0
        rows = repo.events(scenario_id, token, after, limit + 1)
        next_cursor = f"r{rows[limit - 1].resulting_revision}" if len(rows) > limit else None
        return HistoryPage(events=rows[:limit], next_cursor=next_cursor)

    return app


app = create_app(configured_repository())
