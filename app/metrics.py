"""MTTR/MTTA calculations and Prometheus metrics definitions."""

from datetime import UTC, datetime

from prometheus_client import Counter, Gauge, Histogram
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Incident, SeverityEnum, StatusEnum
from app.schemas import MTTRResponse, SummaryMetricsResponse

# ---------------------------------------------------------------------------
# Prometheus Metrics (Requirement 9)
# ---------------------------------------------------------------------------

HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total count of HTTP requests processed by the API.",
    labelnames=["method", "path", "status"],
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency distribution in seconds.",
    labelnames=["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

INCIDENTS_TOTAL = Counter(
    "incidents_total",
    "Total incident state transitions and creations labeled by severity and status.",
    labelnames=["severity", "status"],
)

INCIDENTS_OPEN = Gauge(
    "incidents_open",
    "Current number of non-resolved (open or acknowledged) incidents.",
)

INCIDENT_MTTR_SECONDS = Gauge(
    "incident_mttr_seconds",
    "Rolling Mean Time To Resolve (MTTR) in seconds across all resolved incidents.",
)


# ---------------------------------------------------------------------------
# Formatting & Calculation Helpers
# ---------------------------------------------------------------------------


def format_duration(seconds: int | None) -> str | None:
    """Convert an integer duration in seconds into a human-readable string like '2h 15m'."""
    if seconds is None:
        return None
    if seconds < 60:
        return f"{seconds}s"

    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)

    parts: list[str] = []
    if hours > 0:
        parts.append(f"{hours}h")
    if minutes > 0 or (hours > 0 and secs == 0):
        parts.append(f"{minutes}m")
    if hours == 0 and secs > 0:
        parts.append(f"{secs}s")

    return " ".join(parts)


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize naive datetimes (e.g. from SQLite in tests) to UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def calculate_average_duration_seconds(pairs: list[tuple[datetime, datetime]]) -> int | None:
    """Return rounded average duration in seconds for (start, end) pairs, or None if empty.

    Returning None (serialized as JSON null) instead of 0 when there is no data is critical:
    an MTTR of 0 seconds would falsely imply instantaneous resolution and skew SLA dashboards.
    """
    if not pairs:
        return None

    total_seconds = sum(
        max(0.0, (_ensure_utc(end) - _ensure_utc(start)).total_seconds()) for start, end in pairs
    )
    return int(round(total_seconds / len(pairs)))


def calculate_mttr(
    db: Session,
    *,
    service: str | None = None,
    severity: SeverityEnum | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> MTTRResponse:
    """Compute Mean Time To Resolve (MTTR) across resolved incidents matching optional filters."""
    stmt = select(Incident).where(
        Incident.status == StatusEnum.RESOLVED,
        Incident.resolved_at.is_not(None),
    )

    if service:
        stmt = stmt.where(Incident.service == service)
    if severity:
        stmt = stmt.where(Incident.severity == severity)
    if since:
        stmt = stmt.where(Incident.detected_at >= _ensure_utc(since))
    if until:
        stmt = stmt.where(Incident.detected_at <= _ensure_utc(until))

    incidents = list(db.scalars(stmt).all())
    pairs = [(inc.detected_at, inc.resolved_at) for inc in incidents if inc.resolved_at is not None]

    mttr_seconds = calculate_average_duration_seconds(pairs)
    return MTTRResponse(
        resolved_count=len(pairs),
        mttr_seconds=mttr_seconds,
        mttr_formatted=format_duration(mttr_seconds),
        service=service,
        severity=severity,
        since=since,
        until=until,
    )


def calculate_summary(db: Session) -> SummaryMetricsResponse:
    """Compute counts by status and severity, plus aggregate MTTA and MTTR."""
    incidents = list(db.scalars(select(Incident)).all())

    by_status = {status.value: 0 for status in StatusEnum}
    by_severity = {sev.value: 0 for sev in SeverityEnum}

    ack_pairs: list[tuple[datetime, datetime]] = []
    res_pairs: list[tuple[datetime, datetime]] = []

    for inc in incidents:
        by_status[inc.status.value] = by_status.get(inc.status.value, 0) + 1
        by_severity[inc.severity.value] = by_severity.get(inc.severity.value, 0) + 1

        if inc.acknowledged_at is not None:
            ack_pairs.append((inc.detected_at, inc.acknowledged_at))
        if inc.status == StatusEnum.RESOLVED and inc.resolved_at is not None:
            res_pairs.append((inc.detected_at, inc.resolved_at))

    mtta_seconds = calculate_average_duration_seconds(ack_pairs)
    mttr_seconds = calculate_average_duration_seconds(res_pairs)

    return SummaryMetricsResponse(
        total_incidents=len(incidents),
        by_status=by_status,
        by_severity=by_severity,
        mtta_seconds=mtta_seconds,
        mtta_formatted=format_duration(mtta_seconds),
        mttr_seconds=mttr_seconds,
        mttr_formatted=format_duration(mttr_seconds),
    )


def refresh_prometheus_gauges(db: Session) -> None:
    """Synchronize live Prometheus gauges (open incidents and rolling MTTR) with DB state."""
    summary = calculate_summary(db)
    open_count = summary.by_status.get(StatusEnum.OPEN.value, 0) + summary.by_status.get(
        StatusEnum.ACKNOWLEDGED.value, 0
    )
    INCIDENTS_OPEN.set(open_count)
    if summary.mttr_seconds is not None:
        INCIDENT_MTTR_SECONDS.set(summary.mttr_seconds)
