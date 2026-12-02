from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Depends, FastAPI, Response, status
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app import subscriptions
from app.auth import current_user
from app.dashboard import router as dashboard_router
from app.db import get_engine
from app.log import configure_logging
from app.modules.accounts.api import router as accounts_router
from app.modules.alerts.api import router as alerts_router
from app.modules.bank_import.api import router as bank_import_router
from app.modules.bank_sync.api import router as bank_sync_router
from app.modules.bank_sync.api import webhook_router as bank_sync_webhook_router
from app.modules.forecasting.api import router as forecasting_router
from app.modules.notifications.api import router as notifications_router
from app.modules.notifications.api import (
    unsubscribe_router as notifications_unsubscribe_router,
)
from app.monitoring import init_sentry
from app.problems import ProblemDetails, install_problem_handlers
from app.ratelimit import PublicRouteLimit
from app.security import SecurityMiddleware
from app.settings import docs_enabled, get_settings

log = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Here, not at import: uvicorn applies its own log config after importing the app.
    configure_logging()
    try:
        settings = get_settings()
    except ValidationError as exc:
        # Field names only: the error text can carry the rejected values.
        fields = [".".join(map(str, error["loc"])) for error in exc.errors()]
        log.warning("monitoring.disabled", reason="invalid settings", fields=fields)
    else:
        if init_sentry(settings):
            # Rebuild the stack so Sentry also patches the ExceptionMiddleware that
            # handles a raised HTTPException with a 5xx status.
            app.middleware_stack = None
    subscriptions.register()
    yield


# /docs, /redoc and /openapi.json hand a scanner the route list, so they exist only when
# API_DOCS_ENABLED=true (spec 33, door 6). `app.openapi()` still works for the export.
_docs = docs_enabled()
app = FastAPI(
    title="Headroom API",
    lifespan=lifespan,
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)
install_problem_handlers(app)
# Added first = inner. Security is outermost so every answer, a refusal included, carries
# the headers; the origin rule runs before anything else (spec 33).
app.add_middleware(PublicRouteLimit)
app.add_middleware(SecurityMiddleware)

# Every /v1 route requires a verified Clerk session token: module routers go in here,
# so a new route cannot become public by forgetting a dependency (spec 10, AD-022).
v1 = APIRouter(
    prefix="/v1",
    dependencies=[Depends(current_user)],
    responses={status.HTTP_401_UNAUTHORIZED: {"model": ProblemDetails}},
)
v1.include_router(accounts_router)
v1.include_router(bank_sync_router)
v1.include_router(bank_import_router)
v1.include_router(forecasting_router)
v1.include_router(alerts_router)
v1.include_router(dashboard_router)
v1.include_router(notifications_router)
app.include_router(v1)

# The one exception to the rule above (AD-049): providers cannot send a Clerk token, so
# their webhooks live here, and each route verifies the provider's signature instead.
webhooks = APIRouter(prefix="/v1/webhooks")
webhooks.include_router(bank_sync_webhook_router)
app.include_router(webhooks)

# The second exception (spec 28, door 4): an email's unsubscribe link must work signed
# out, from the footer's page and from a mail client's one-click POST. The token in the
# path is its only credential.
unsubscribe = APIRouter(prefix="/v1/unsubscribe")
unsubscribe.include_router(notifications_unsubscribe_router)
app.include_router(unsubscribe)


class LiveStatus(BaseModel):
    status: Literal["ok"]


class ReadyStatus(BaseModel):
    status: Literal["ok", "unavailable"]


@app.get("/healthz/live", response_model=LiveStatus)
def live() -> LiveStatus:
    return LiveStatus(status="ok")


@app.get(
    "/healthz/ready",
    response_model=ReadyStatus,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadyStatus}},
)
def ready(
    response: Response, engine: Annotated[Engine, Depends(get_engine)]
) -> ReadyStatus:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyStatus(status="unavailable")
    return ReadyStatus(status="ok")
