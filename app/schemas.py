"""Pydantic request and response schemas for the Incident Metrics API."""

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import SeverityEnum, StatusEnum


def _ensure_utc_and_not_future(value: datetime) -> datetime:
    """Normalize timestamp to UTC and reject timestamps set in the future."""
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if normalized > datetime.now(UTC):
        raise ValueError("detected_at cannot be in the future")
    return normalized


class IncidentCreate(BaseModel):
    """Payload for registering a new operational incident."""

    title: str = Field(
        ...,
        min_length=3,
        max_length=200,
        examples=["Elevated 5xx error rate on checkout gateway"],
    )
    description: str | None = Field(default=None, max_length=4000)
    severity: SeverityEnum = Field(..., examples=[SeverityEnum.HIGH])
    service: str = Field(..., min_length=1, max_length=120, examples=["payment-gateway"])
    detected_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="UTC timestamp when the incident was detected (cannot be in the future).",
    )

    @field_validator("title", "service")
    @classmethod
    def strip_whitespace(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank or whitespace only")
        return stripped

    @field_validator("detected_at")
    @classmethod
    def validate_detected_at(cls, value: datetime) -> datetime:
        return _ensure_utc_and_not_future(value)


class IncidentUpdate(BaseModel):
    """Partial update payload for an existing incident."""

    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    severity: SeverityEnum | None = None
    service: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("title", "service")
    @classmethod
    def strip_optional_whitespace(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank or whitespace only")
        return stripped


class IncidentResponse(BaseModel):
    """Serialized representation of an incident record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: str | None
    severity: SeverityEnum
    service: str
    status: StatusEnum
    detected_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class IncidentListResponse(BaseModel):
    """Paginated list of incidents."""

    items: list[IncidentResponse]
    total: int
    limit: int
    offset: int


class MTTRResponse(BaseModel):
    """Aggregated Mean Time To Resolve (MTTR) calculation output."""

    resolved_count: int
    mttr_seconds: int | None = Field(
        default=None,
        description="Mean resolution time in seconds, or null if no resolved incidents match.",
    )
    mttr_formatted: str | None = Field(
        default=None,
        description="Human-readable duration (e.g. '2h 15m'), or null if no incidents match.",
    )
    service: str | None = None
    severity: SeverityEnum | None = None
    since: datetime | None = None
    until: datetime | None = None


class SummaryMetricsResponse(BaseModel):
    """Operational summary including counts by status/severity, MTTA, and MTTR."""

    total_incidents: int
    by_status: dict[str, int]
    by_severity: dict[str, int]
    mtta_seconds: int | None
    mtta_formatted: str | None
    mttr_seconds: int | None
    mttr_formatted: str | None


class ErrorDetail(BaseModel):
    """Consistent error object returned across all custom error responses."""

    code: str
    message: str


class ErrorResponse(BaseModel):
    """Envelope matching {'detail': {'code': '...', 'message': '...'}}."""

    detail: ErrorDetail
