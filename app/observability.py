"""OpenTelemetry tracing setup, Prometheus /metrics endpoint, and structured JSON logging."""

import json
import logging
import sys
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from threading import Lock

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.engine import Engine
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.config import Settings
from app.metrics import HTTP_REQUEST_DURATION_SECONDS, HTTP_REQUESTS_TOTAL

PUBLIC_PATH_PREFIXES = ("/health", "/metrics", "/docs", "/openapi.json", "/redoc")


class JsonLogFormatter(logging.Formatter):
    """Format log records as single-line JSON objects for log aggregators (Loki/ELK)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for attr in ("method", "path", "status", "duration_ms", "request_id"):
            if hasattr(record, attr):
                payload[attr] = getattr(record, attr)
        return json.dumps(payload)


def configure_logging(log_level: str = "INFO") -> logging.Logger:
    """Configure application-wide JSON structured logger."""
    logger = logging.getLogger("incident_metrics_api")
    logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    logger.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    logger.addHandler(handler)
    logger.propagate = False
    return logger


class SlidingWindowRateLimiter:
    """Simple in-memory sliding-window rate limiter keyed by API key.

    Note: In-memory state is per-process and not shared across Kubernetes replicas.
    In production, rate limiting should be enforced at the API Gateway (e.g. Kong) or via Redis.
    """

    def __init__(self, max_requests: int, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def is_allowed(self, key: str) -> bool:
        if self.max_requests <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def _normalize_metric_path(path: str) -> str:
    """Collapse dynamic UUID path segments into '/{id}' to prevent high-cardinality labels."""
    segments = path.split("/")
    normalized: list[str] = []
    for seg in segments:
        if not seg:
            continue
        try:
            uuid.UUID(seg)
            normalized.append("{id}")
        except ValueError:
            normalized.append(seg)
    return "/" + "/".join(normalized)


def is_public_path(path: str) -> bool:
    """Return True if the request path bypasses API key authentication."""
    return path == "/" or any(path.startswith(prefix) for prefix in PUBLIC_PATH_PREFIXES)


class ObservabilityAndSecurityMiddleware(BaseHTTPMiddleware):
    """Unified middleware for X-Request-ID, JSON logging, Prometheus, API key auth, & rate limit."""

    def __init__(
        self,
        app: FastAPI,
        settings: Settings,
        rate_limiter: SlidingWindowRateLimiter,
        logger: logging.Logger,
    ) -> None:
        super().__init__(app)
        self.settings = settings
        self.rate_limiter = rate_limiter
        self.logger = logger

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start_time = time.perf_counter()
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id

        path = request.url.path
        method = request.method

        # Edge authentication & per-key rate limiting for protected endpoints
        if method != "OPTIONS" and not is_public_path(path):
            api_key = request.headers.get("X-API-Key")
            if not api_key or api_key != self.settings.api_key:
                response = JSONResponse(
                    status_code=401,
                    content={
                        "detail": {
                            "code": "UNAUTHORIZED",
                            "message": "Invalid or missing X-API-Key header.",
                        }
                    },
                )
                return self._finalize(request, response, start_time, request_id)

            # When fronted by Kong Gateway (RATE_LIMIT_ENABLED=false), rate limiting is enforced
            # at the edge so multiple upstream replicas share a single gateway quota.
            if self.settings.rate_limit_enabled and not self.rate_limiter.is_allowed(api_key):
                response = JSONResponse(
                    status_code=429,
                    content={
                        "detail": {
                            "code": "RATE_LIMIT_EXCEEDED",
                            "message": "Rate limit exceeded for this API key. Please retry later.",
                        }
                    },
                )
                return self._finalize(request, response, start_time, request_id)

        response = await call_next(request)
        return self._finalize(request, response, start_time, request_id)

    def _finalize(
        self,
        request: Request,
        response: Response,
        start_time: float,
        request_id: str,
    ) -> Response:
        duration_seconds = time.perf_counter() - start_time
        duration_ms = round(duration_seconds * 1000, 2)
        metric_path = _normalize_metric_path(request.url.path)

        HTTP_REQUESTS_TOTAL.labels(
            method=request.method,
            path=metric_path,
            status=str(response.status_code),
        ).inc()
        HTTP_REQUEST_DURATION_SECONDS.labels(
            method=request.method,
            path=metric_path,
        ).observe(duration_seconds)

        response.headers["X-Request-ID"] = request_id

        self.logger.info(
            "http_request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
                "request_id": request_id,
            },
        )
        return response


_otel_initialized = False


def setup_opentelemetry(app: FastAPI, engine: Engine, settings: Settings) -> None:
    """Instrument FastAPI and SQLAlchemy with OpenTelemetry OTLP or Console fallback."""
    global _otel_initialized
    if _otel_initialized:
        return

    resource = Resource.create({"service.name": settings.otel_service_name})
    provider = TracerProvider(resource=resource)

    if settings.otel_exporter_otlp_endpoint:
        exporter = OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint, insecure=True)
        provider.add_span_processor(BatchSpanProcessor(exporter))
    elif settings.otel_console_fallback:
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))

    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
    SQLAlchemyInstrumentor().instrument(engine=engine, tracer_provider=provider)
    _otel_initialized = True


def metrics_endpoint() -> Response:
    """Expose Prometheus metrics in text format."""
    return PlainTextResponse(
        content=generate_latest().decode("utf-8"),
        media_type=CONTENT_TYPE_LATEST,
    )
