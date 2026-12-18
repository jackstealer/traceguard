import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.api import (
    alerts, auth, datasets, detection, graph, health, insights, investigations, simulator, transactions, users,
    integrations, saml, scim, sso, teams, watchlists,
)
from app.core.config import get_settings
from app.core.logging import configure_logging

log = logging.getLogger("traceguard")
_metrics = {"requests": 0, "errors_5xx": 0, "started": time.time()}


def error_body(code: str, message: str, details=None) -> dict:
    return {"error": {"code": code, "message": message, "details": details}}


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        from app.core.db import SessionLocal
        from app.services.detection.runner import fail_stale_runs
        try:
            with SessionLocal() as db:
                if n := fail_stale_runs(db):
                    log.warning("marked %d interrupted detection run(s) as failed", n)
        except Exception:  # DB not ready: health endpoint will report it; don't block startup
            log.exception("startup recovery skipped")
        task = asyncio.create_task(_retention_loop()) if settings.retention_purge_hours > 0 else None
        yield
        if task:
            task.cancel()

    async def _retention_loop() -> None:
        from app.services.datasets import scheduled_purge
        await asyncio.sleep(60)
        while True:
            try:
                if purged := await asyncio.to_thread(scheduled_purge):
                    log.warning("retention purge deleted dataset(s) %s", purged)
            except Exception:
                log.exception("scheduled retention purge failed")
            await asyncio.sleep(settings.retention_purge_hours * 3600)

    docs = not settings.is_production  # no public API map in production
    app = FastAPI(
        title="TraceGuard API",
        version=__version__,
        description="Financial transaction network investigation platform. "
                    "Automated outputs are analytical leads for human review.",
        lifespan=lifespan,
        docs_url="/api/docs" if docs else None, redoc_url=None,
        openapi_url="/api/openapi.json" if docs else None,
    )
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        rid = uuid.uuid4().hex[:12]
        start = time.perf_counter()
        response = await call_next(request)
        log.info("request", extra={"request_id": rid, "method": request.method,
                                   "path": request.url.path, "status": response.status_code,
                                   "duration_ms": round((time.perf_counter() - start) * 1000, 1)})
        response.headers["X-Request-ID"] = rid
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Cache-Control", "no-store")  # API responses carry personal data
        _metrics["requests"] += 1
        if response.status_code >= 500:
            _metrics["errors_5xx"] += 1
        return response

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        d = exc.detail
        body = (error_body(f"http_{exc.status_code}", str(d.get("message")), d.get("problems")) if isinstance(d, dict)
                else error_body(f"http_{exc.status_code}", str(d)))
        return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        details = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse(error_body("validation_error", "Request validation failed", details),
                            status_code=422)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse(error_body("internal_error", "Unexpected server error"), status_code=500)

    from fastapi import Depends
    from app.services.access import dataset_param_guard
    for module in (health, auth, users, datasets, transactions, graph, simulator, detection, alerts, investigations,
                   insights, watchlists, teams, integrations, sso, saml):
        # Every route that names a dataset_id (path or query) is checked against team membership.
        app.include_router(module.router, dependencies=[Depends(dataset_param_guard)])
    app.include_router(scim.router)  # authenticates with an API key bearer token, never names a dataset
    app.add_exception_handler(scim.ScimError, lambda _req, exc: scim.scim_error_response(exc))
    return app


app = create_app()
