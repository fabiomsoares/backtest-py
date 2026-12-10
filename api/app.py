"""Local-only API and web interface for backtest setups and runs."""

import os
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from api.auth import LocalAuth, LoginRateLimitError, SESSION_SECONDS
from api.catalog import algorithms as algorithm_catalog
from api.models.schemas import (
    AlgorithmSourceUpdate,
    BacktestSetup,
    LinearTradingRulesDraft,
    LoginRequest,
    OptimizationDraft,
    RunRequest,
)
from api.catalog import DEFAULT_SOURCES
from api.results import ResultReader
from api.run_service import RunService
from api.store import OptimizationStore, SetupStore, TradingRulesStore
from backtest.strategies.dsl import AlgorithmDSL, DSLValidationError
from api.uploads import UploadStore

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(database_path: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.auth = LocalAuth(os.environ.get("BACKTEST_APP_PASSWORD", ""))
        app.state.store = SetupStore(database_path)
        app.state.optimizations = OptimizationStore(database_path)
        app.state.trading_rules = TradingRulesStore(database_path)
        app.state.uploads = UploadStore(database_path.parent / (database_path.stem + "_uploads"))
        app.state.runs = RunService(database_path, app.state.uploads)
        app.state.results = ResultReader(
            Path(os.environ.get("BACKTEST_RESULTS_DB", "data/backtest_results.sqlite3"))
        )
        try:
            yield
        finally:
            app.state.runs.close()

    app = FastAPI(
        title="Backtest local workspace", lifespan=lifespan, docs_url=None, redoc_url=None
    )

    @app.exception_handler(RequestValidationError)
    async def validation_errors(request: Request, exc: RequestValidationError):
        if request.url.path == "/api/auth/login":
            return JSONResponse({"detail": "Invalid login request"}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.middleware("http")
    async def local_requests_only(request: Request, call_next):
        host = request.headers.get("host", "")
        try:
            parsed_host = urlsplit("http://" + host)
            hostname = parsed_host.hostname
            _ = parsed_host.port
            remote_is_loopback = (
                bool(request.client) and ip_address(request.client.host).is_loopback
            )
        except ValueError:
            return JSONResponse({"detail": "Local access only"}, status_code=403)
        if (
            not remote_is_loopback
            or hostname not in ("localhost", "127.0.0.1", "::1")
            or parsed_host.username is not None
            or parsed_host.password is not None
            or parsed_host.path
            or parsed_host.query
            or parsed_host.fragment
        ):
            return JSONResponse({"detail": "Local access only"}, status_code=403)
        origin = request.headers.get("origin")
        expected_origin = "{}://{}".format(request.url.scheme, host)
        if origin is not None and origin != expected_origin:
            return JSONResponse(
                {"detail": "Cross-origin requests are not allowed"}, status_code=403
            )
        if request.url.path.startswith("/api/") and request.url.path != "/api/auth/login":
            token = request.cookies.get("backtest_session", "")
            if not request.app.state.auth.authenticated(token):
                return JSONResponse({"detail": "Authentication required"}, status_code=401)
        if (
            request.method in ("POST", "PUT")
            and request.url.path
            in (
                "/api/setups",
                "/api/auth/login",
                "/api/trading-rules",
                "/api/optimizations",
                "/api/runs",
                "/api/algorithms/validate",
            )
        ) or (request.method == "PUT" and request.url.path.endswith("/algorithm")):
            content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                return JSONResponse({"detail": "JSON content required"}, status_code=415)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/auth/login")
    def login(credentials: LoginRequest, request: Request):
        try:
            token = request.app.state.auth.login(credentials.password)
        except LoginRateLimitError as exc:
            raise HTTPException(
                status_code=429, detail=str(exc), headers={"Retry-After": "60"}
            ) from exc
        if token is None:
            raise HTTPException(status_code=401, detail="Invalid password")
        response = JSONResponse({"authenticated": True})
        response.set_cookie(
            "backtest_session",
            token,
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        return response

    @app.get("/api/auth/session")
    def session():
        return {"authenticated": True}

    @app.post("/api/auth/logout")
    def logout(request: Request):
        request.app.state.auth.logout(request.cookies.get("backtest_session", ""))
        response = JSONResponse({"authenticated": False})
        response.delete_cookie("backtest_session", httponly=True, samesite="strict")
        return response

    @app.get("/api/algorithms")
    def algorithms():
        return algorithm_catalog()

    @app.post("/api/algorithms/validate")
    def validate_algorithm_source(update: AlgorithmSourceUpdate):
        try:
            return AlgorithmDSL.validate(update.source)
        except DSLValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/setups")
    def list_setups(request: Request):
        return request.app.state.store.list()

    @app.get("/api/setups/{identifier}")
    def get_setup(identifier: str, request: Request):
        record = request.app.state.store.get(identifier)
        if record is None:
            raise HTTPException(status_code=404, detail="Backtest setup not found")
        return record

    @app.get("/api/setups/{identifier}/algorithm")
    def get_setup_algorithm(identifier: str, request: Request):
        record = request.app.state.store.get(identifier)
        if record is None:
            raise HTTPException(status_code=404, detail="Backtest setup not found")
        setup = record["setup"]
        return {
            "id": identifier,
            "version": setup.get("algorithm_version", 1),
            "source": setup.get("algorithm_source") or DEFAULT_SOURCES[setup["algorithm"]],
        }

    @app.put("/api/setups/{identifier}/algorithm")
    def save_setup_algorithm(identifier: str, update: AlgorithmSourceUpdate, request: Request):
        try:
            validation = AlgorithmDSL.validate(update.source)
        except DSLValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        record = request.app.state.store.save_algorithm_source(identifier, update.source)
        if record is None:
            raise HTTPException(status_code=404, detail="Backtest setup not found")
        return {**record, "validation": validation}

    @app.get("/api/trading-rules")
    def trading_rules(request: Request):
        return request.app.state.trading_rules.list()

    @app.post("/api/trading-rules")
    def save_trading_rules(rules: LinearTradingRulesDraft, request: Request):
        return request.app.state.trading_rules.save(rules)

    @app.post("/api/setups", status_code=201)
    def save_setup(setup: BacktestSetup, request: Request):
        if setup.source.kind == "upload":
            identifier = setup.source.upload_id
            if identifier is None or not request.app.state.uploads.exists(identifier):
                raise HTTPException(status_code=422, detail="Uploaded data source not found")
            request.app.state.uploads.check_timestamp(identifier, setup.timestamp_column)
        return request.app.state.store.save(setup)

    @app.get("/api/optimizations")
    def optimizations(request: Request):
        return request.app.state.optimizations.list()

    @app.post("/api/optimizations", status_code=201)
    def save_optimization(draft: OptimizationDraft, request: Request):
        record = request.app.state.store.get(str(draft.setup_id))
        if record is None:
            raise HTTPException(status_code=404, detail="Backtest setup not found")
        try:
            setup = BacktestSetup.model_validate(record["setup"])
            draft.validate_for_setup(setup)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return request.app.state.optimizations.save(draft)

    @app.post("/api/optimization-runs")
    def start_optimization():
        raise HTTPException(
            status_code=503,
            detail="Optimization is unavailable until causal execution and resumable genetic jobs are implemented.",
        )

    @app.post("/api/uploads", status_code=201)
    async def upload(request: Request):
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/octet-stream":
            raise HTTPException(status_code=415, detail="Parquet binary content required")
        return {"upload_id": await request.app.state.uploads.save(request)}

    @app.get("/api/results")
    def results(request: Request, limit: int = 50, offset: int = 0):
        if not 1 <= limit <= 100 or not 0 <= offset <= 1000000:
            raise HTTPException(status_code=422, detail="Invalid pagination")
        return request.app.state.results.list(limit, offset)

    @app.get("/api/results/{identifier}")
    def result(identifier: UUID, request: Request):
        value = request.app.state.results.get(identifier)
        if value is None:
            raise HTTPException(status_code=404, detail="Result not found")
        return value

    @app.post("/api/runs", status_code=202)
    def start_run(draft: RunRequest, request: Request):
        record = request.app.state.store.get(str(draft.setup_id))
        if record is None:
            raise HTTPException(status_code=404, detail="Backtest setup not found")
        setup = BacktestSetup.model_validate(record["setup"])
        if setup.algorithm != "one-bar-momentum":
            raise HTTPException(
                status_code=422, detail="Only one-bar momentum is available for causal execution"
            )
        rules = request.app.state.trading_rules.get(setup.broker, setup.trading_pair)
        if rules is None:
            raise HTTPException(
                status_code=422, detail="Trading rules for this broker and pair are required"
            )
        try:
            return request.app.state.runs.start(
                setup, LinearTradingRulesDraft.model_validate(rules["rules"])
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/runs")
    def list_runs(request: Request, limit: int = 50, offset: int = 0):
        if not 1 <= limit <= 100 or not 0 <= offset <= 1000000:
            raise HTTPException(status_code=422, detail="Invalid pagination")
        return request.app.state.runs.list(limit, offset)

    @app.get("/api/runs/{identifier}")
    def get_run(identifier: UUID, request: Request):
        record = request.app.state.runs.get(str(identifier))
        if record is None:
            raise HTTPException(status_code=404, detail="Run not found")
        return record

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/algorithm-editor", include_in_schema=False)
    def algorithm_editor():
        return FileResponse(STATIC_DIR / "algorithm.html")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app


app = create_app(Path(os.environ.get("BACKTEST_APP_DB", "data/local_app.sqlite3")))
