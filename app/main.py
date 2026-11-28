"""FastAPI application entrypoint, routers, error handlers, and middlewares."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.config import Settings, get_settings
from app.database import engine
from app.observability import (
    ObservabilityAndSecurityMiddleware,
    SlidingWindowRateLimiter,
    configure_logging,
    metrics_endpoint,
    setup_opentelemetry,
)
from app.routers import health, incidents


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = custom_settings or get_settings()
    logger = configure_logging(settings.log_level)
    rate_limiter = SlidingWindowRateLimiter(max_requests=settings.rate_limit_per_minute)

    application = FastAPI(
        title="Incident Metrics API",
        description=(
            "Operational incident tracking REST API with MTTR/MTTA SLA calculations, "
            "Prometheus metrics, and OpenTelemetry tracing."
        ),
        version=__version__,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    application.state.rate_limiter = rate_limiter
    application.state.settings = settings

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_middleware(
        ObservabilityAndSecurityMiddleware,
        settings=settings,
        rate_limiter=rate_limiter,
        logger=logger,
    )

    @application.exception_handler(HTTPException)
    async def custom_http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "code" in exc.detail and "message" in exc.detail:
            detail_payload = exc.detail
        else:
            detail_payload = {
                "code": f"HTTP_{exc.status_code}",
                "message": str(exc.detail),
            }
        return JSONResponse(status_code=exc.status_code, content={"detail": detail_payload})

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        first_msg = (
            errors[0].get("msg", "Invalid request payload") if errors else "Validation error"
        )
        loc = ".".join(str(part) for part in errors[0].get("loc", [])) if errors else "body"
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "VALIDATION_ERROR",
                    "message": f"{loc}: {first_msg}",
                }
            },
        )

    application.include_router(health.router)
    application.include_router(incidents.router)
    application.add_api_route("/metrics", metrics_endpoint, methods=["GET"], tags=["Observability"])

    setup_opentelemetry(application, engine, settings)
    return application


app = create_app()
