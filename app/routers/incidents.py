"""CRUD, lifecycle transitions, and MTTR/SLA metrics endpoints for incidents."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.metrics import (
    INCIDENTS_TOTAL,
    calculate_mttr,
    calculate_summary,
    refresh_prometheus_gauges,
)
from app.models import Incident, SeverityEnum, StatusEnum
from app.schemas import (
    IncidentCreate,
    IncidentListResponse,
    IncidentResponse,
    IncidentUpdate,
    MTTRResponse,
    SummaryMetricsResponse,
)

router = APIRouter(prefix="/api/v1", tags=["Incidents & Metrics"])


def _raise_error(status_code: int, code: str, message: str) -> None:
    """Raise an HTTPException with the standard {'code': ..., 'message': ...} detail payload."""
    raise HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message},
    )


def _get_incident_or_404(db: Session, incident_id: uuid.UUID) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        _raise_error(
            status.HTTP_404_NOT_FOUND,
            "INCIDENT_NOT_FOUND",
            f"Incident '{incident_id}' was not found.",
        )
    return incident  # type: ignore[return-value]


@router.post(
    "/incidents",
    response_model=IncidentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_incident(
    payload: IncidentCreate,
    response: Response,
    db: Session = Depends(get_db),
) -> Incident:
    """Register a new operational incident in 'open' status."""
    incident = Incident(
        title=payload.title,
        description=payload.description,
        severity=payload.severity,
        service=payload.service,
        status=StatusEnum.OPEN,
        detected_at=payload.detected_at,
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)

    INCIDENTS_TOTAL.labels(
        severity=incident.severity.value,
        status=incident.status.value,
    ).inc()
    refresh_prometheus_gauges(db)

    response.headers["Location"] = f"/api/v1/incidents/{incident.id}"
    return incident


@router.get("/incidents", response_model=IncidentListResponse)
def list_incidents(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status_filter: StatusEnum | None = Query(default=None, alias="status"),
    severity: SeverityEnum | None = Query(default=None),
    service: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> IncidentListResponse:
    """List incidents with pagination and optional status, severity, and service filters."""
    base_stmt = select(Incident)
    count_stmt = select(func.count()).select_from(Incident)

    filters = []
    if status_filter is not None:
        filters.append(Incident.status == status_filter)
    if severity is not None:
        filters.append(Incident.severity == severity)
    if service is not None:
        filters.append(Incident.service == service)

    if filters:
        base_stmt = base_stmt.where(*filters)
        count_stmt = count_stmt.where(*filters)

    total = int(db.scalar(count_stmt) or 0)
    items = list(
        db.scalars(
            base_stmt.order_by(Incident.detected_at.desc()).offset(offset).limit(limit)
        ).all()
    )

    return IncidentListResponse(
        items=[IncidentResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/incidents/{incident_id}", response_model=IncidentResponse)
def get_incident(
    incident_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> Incident:
    """Fetch a single incident by UUID."""
    return _get_incident_or_404(db, incident_id)


@router.patch("/incidents/{incident_id}", response_model=IncidentResponse)
def update_incident(
    incident_id: uuid.UUID,
    payload: IncidentUpdate,
    db: Session = Depends(get_db),
) -> Incident:
    """Partially update mutable metadata of an existing incident."""
    incident = _get_incident_or_404(db, incident_id)
    update_data = payload.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(incident, field, value)

    incident.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(incident)
    return incident


@router.post("/incidents/{incident_id}/acknowledge", response_model=IncidentResponse)
def acknowledge_incident(
    incident_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> Incident:
    """Transition an open incident to 'acknowledged' and record acknowledged_at."""
    incident = _get_incident_or_404(db, incident_id)

    if incident.status == StatusEnum.ACKNOWLEDGED:
        _raise_error(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            "Incident is already acknowledged.",
        )
    if incident.status == StatusEnum.RESOLVED:
        _raise_error(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            "Cannot acknowledge an incident that has already been resolved.",
        )

    now = datetime.now(UTC)
    detected = (
        incident.detected_at.replace(tzinfo=UTC)
        if incident.detected_at.tzinfo is None
        else incident.detected_at.astimezone(UTC)
    )
    incident.status = StatusEnum.ACKNOWLEDGED
    incident.acknowledged_at = max(now, detected)
    incident.updated_at = now

    db.commit()
    db.refresh(incident)

    INCIDENTS_TOTAL.labels(
        severity=incident.severity.value,
        status=incident.status.value,
    ).inc()
    refresh_prometheus_gauges(db)
    return incident


@router.post("/incidents/{incident_id}/resolve", response_model=IncidentResponse)
def resolve_incident(
    incident_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> Incident:
    """Transition an open or acknowledged incident to 'resolved' and update rolling MTTR."""
    incident = _get_incident_or_404(db, incident_id)

    if incident.status == StatusEnum.RESOLVED:
        _raise_error(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            "Incident is already resolved.",
        )

    now = datetime.now(UTC)
    detected = (
        incident.detected_at.replace(tzinfo=UTC)
        if incident.detected_at.tzinfo is None
        else incident.detected_at.astimezone(UTC)
    )
    resolved_ts = max(now, detected)

    if incident.acknowledged_at is None:
        incident.acknowledged_at = resolved_ts
    incident.status = StatusEnum.RESOLVED
    incident.resolved_at = resolved_ts
    incident.updated_at = now

    db.commit()
    db.refresh(incident)

    INCIDENTS_TOTAL.labels(
        severity=incident.severity.value,
        status=incident.status.value,
    ).inc()
    refresh_prometheus_gauges(db)
    return incident


@router.delete("/incidents/{incident_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_incident(
    incident_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> Response:
    """Delete an incident record by UUID."""
    incident = _get_incident_or_404(db, incident_id)
    db.delete(incident)
    db.commit()
    refresh_prometheus_gauges(db)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/metrics/mttr", response_model=MTTRResponse)
def get_mttr_metrics(
    service: str | None = Query(default=None),
    severity: SeverityEnum | None = Query(default=None),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
) -> MTTRResponse:
    """Return aggregated MTTR in seconds and formatted string for resolved incidents."""
    return calculate_mttr(
        db,
        service=service,
        severity=severity,
        since=since,
        until=until,
    )


@router.get("/metrics/summary", response_model=SummaryMetricsResponse)
def get_summary_metrics(db: Session = Depends(get_db)) -> SummaryMetricsResponse:
    """Return incident counts by status and severity along with overall MTTA and MTTR."""
    return calculate_summary(db)
