"""Local-only API and web interface for backtest setup drafts."""

import os
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from api.models.schemas import BacktestSetup
from api.store import SetupStore

STATIC_DIR = Path(__file__).resolve().parent / "static"
EXECUTION_UNAVAILABLE = (
    "Execution is unavailable until the causal engine and this algorithm are implemented."
)


def create_app(database_path: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = SetupStore(database_path)
        yield

    app = FastAPI(
        title="Backtest local workspace", lifespan=lifespan, docs_url=None, redoc_url=None
    )

    @app.middleware("http")
    async def local_requests_only(request: Request, call_next):
        host = request.headers.get("host", "")
        try:
            parsed_host = urlsplit("http://" + host)
            hostname = parsed_host.hostname
            _ = parsed_host.port
            remote_is_loopback = bool(request.client) and ip_address(request.client.host).is_loopback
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
            return JSONResponse({"detail": "Cross-origin requests are not allowed"}, status_code=403)
        if request.method == "POST" and request.url.path == "/api/setups":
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

    @app.get("/api/algorithms")
    def algorithms():
        return [
            {
                "id": "consecutive-limit",
                "name": "Consecutive candle limit",
                "status": "planned",
                "description": (
                    "Limit entries after consecutive up or down candles, with a session "
                    "window, risk/reward targets and daily limits."
                ),
            }
        ]

    @app.get("/api/setups")
    def list_setups(request: Request):
        return request.app.state.store.list()

    @app.post("/api/setups", status_code=201)
    def save_setup(setup: BacktestSetup, request: Request):
        return request.app.state.store.save(setup)

    @app.post("/api/runs")
    def start_run():
        raise HTTPException(status_code=503, detail=EXECUTION_UNAVAILABLE)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app


app = create_app(Path(os.environ.get("BACKTEST_APP_DB", "data/local_app.sqlite3")))
