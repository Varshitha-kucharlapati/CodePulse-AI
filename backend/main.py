import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from starlette.exceptions import HTTPException
from xgboost.core import XGBoostError

from backend.analysis.routes import router as analysis_router
from backend.api.documentation import router as documentation_router
from backend.api.errors import ERRORS, problem
from backend.api.routes import router as resource_router
from backend.auth.core import Settings
from backend.auth.github import router as github_router
from backend.auth.organizations import router as organizations_router
from backend.auth.routes import router as auth_router
from backend.database.session import make_engine
from backend.github.automation.routes import router as github_automation_router
from backend.github.routes import legacy as legacy_github_router
from backend.github.routes import router as github_integration_router
from backend.jobs.routes import router as job_router
from backend.logging_config import configure_logging
from backend.mlops.routes import router as mlops_router
from backend.prediction.routes import router as prediction_router
from backend.prediction.runtime import load_model
from backend.regression.routes import router as regression_router
from backend.release.routes import router as release_router
from backend.security.http import BodyLimit

logger = logging.getLogger("codepulse.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    configure_logging(os.getenv("LOG_LEVEL", "INFO"))
    app.state.auth_settings = Settings.load()
    app.state.auth_engine = make_engine()
    try:
        app.state.ci_model = load_model()
    except (OSError, ValueError, KeyError, TypeError, EOFError, ImportError, XGBoostError):
        app.state.ci_model = None
        logger.warning("CI prediction model unavailable")
    try:
        logger.info("API started")
        yield
    finally:
        app.state.auth_engine.dispose()
    logger.info("API stopped")


app = FastAPI(
    title="CodePulse AI",
    version="1.0.0",
    description="Organization-scoped engineering analysis and CI decision support.",
    openapi_url="/api/v1/openapi.json",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)
app.add_middleware(BodyLimit)
app.include_router(documentation_router)

v1 = APIRouter(prefix="/api/v1", responses=ERRORS)
health = APIRouter(tags=["health"])
shared = (
    auth_router,
    prediction_router,
    analysis_router,
    regression_router,
    release_router,
    github_router,
    organizations_router,
    github_integration_router,
)
for router in shared:
    v1.include_router(router)
    app.include_router(router, prefix="/api", include_in_schema=False)
app.include_router(legacy_github_router, prefix="/api", include_in_schema=False)
v1.include_router(resource_router)
v1.include_router(job_router)
v1.include_router(github_automation_router)
v1.include_router(mlops_router)


@app.exception_handler(HTTPException)
async def http_failure(request: Request, error: HTTPException):
    return problem(request, error.status_code, detail=error.detail, headers=error.headers)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    fields = [{"location": issue["loc"], "code": issue["type"]} for issue in error.errors()]
    return problem(
        request,
        422,
        code="validation_error",
        detail="Check your input and try again.",
        fields=fields,
    )


@app.exception_handler(PermissionError)
async def permission_failure(request: Request, error: PermissionError):
    return problem(request, 403, detail="Organization membership or permission required")


@app.middleware("http")
async def log_request(request: Request, call_next):
    started = perf_counter()
    request.state.request_id = str(uuid4())
    status = 500
    try:
        try:
            response = await call_next(request)
        except IntegrityError:
            response = problem(request, 409, code="database_conflict")
        except OperationalError:
            response = problem(request, 503, code="database_unavailable")
        except Exception as exc:
            logger.error(
                "Unhandled API error",
                extra={
                    "error_type": type(exc).__name__,
                    "request_id": request.state.request_id,
                },
            )
            response = problem(request, 500, code="internal_error")
        status = response.status_code
        response.headers["X-Request-ID"] = request.state.request_id
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
        return response
    finally:
        logger.info(
            "HTTP request",
            extra={
                "method": request.method,
                "request_id": request.state.request_id,
                "path": getattr(request.scope.get("route"), "path", "<unmatched>"),
                "status": status,
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            },
        )


@health.get("/health/live")
async def liveness() -> dict[str, str]:
    return {"status": "ok"}


@health.get("/health/ready", response_model=dict[str, str])
def readiness(request: Request):
    try:
        with request.app.state.auth_engine.connect() as connection:
            encoding = connection.exec_driver_sql("SHOW server_encoding").scalar_one()
    except SQLAlchemyError as exc:
        logger.warning("Database unavailable", extra={"error_type": type(exc).__name__})
        return problem(
            request,
            503,
            code="database_unavailable",
            extra={"status": "unavailable", "database": "down"},
        )
    if encoding != "UTF8":
        return problem(
            request,
            503,
            code="database_encoding_unsupported",
            detail="CodePulse requires a UTF-8 PostgreSQL database.",
            extra={"status": "unavailable", "database": "incompatible"},
        )
    return {"status": "ok", "database": "up"}


v1.include_router(health)
app.include_router(health, prefix="/api", include_in_schema=False)
app.include_router(v1)
app.add_api_route("/openapi.json", app.openapi, include_in_schema=False)
