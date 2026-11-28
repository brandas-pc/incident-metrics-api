"""Critical unit and integration tests for MTTR, MTTA, and SLA summary calculations."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.metrics import calculate_average_duration_seconds, format_duration
from app.models import Incident, SeverityEnum, StatusEnum


def test_format_duration_human_readable() -> None:
    """Verify duration formatting across seconds, minutes, and hours."""
    assert format_duration(None) is None
    assert format_duration(45) == "45s"
    assert format_duration(60) == "1m"
    assert format_duration(125) == "2m 5s"
    assert format_duration(3600) == "1h 0m"
    assert format_duration(8100) == "2h 15m"


def test_calculate_average_duration_returns_none_when_empty() -> None:
    """When no resolved incidents exist, MTTR must be None (null in JSON) — never 0."""
    assert calculate_average_duration_seconds([]) is None


def test_mttr_endpoint_returns_null_when_no_resolved_incidents(
    client: TestClient,
    auth_headers: dict[str, str],
    db_session: Session,
) -> None:
    """Ensure /metrics/mttr and /summary return null instead of 0 when no incidents are resolved."""
    now = datetime.now(UTC)
    open_incident = Incident(
        title="Unresolved network packet loss",
        severity=SeverityEnum.HIGH,
        service="core-router",
        status=StatusEnum.OPEN,
        detected_at=now - timedelta(hours=1),
    )
    db_session.add(open_incident)
    db_session.commit()

    mttr_res = client.get("/api/v1/metrics/mttr", headers=auth_headers)
    assert mttr_res.status_code == 200
    mttr_data = mttr_res.json()
    assert mttr_data["resolved_count"] == 0
    assert mttr_data["mttr_seconds"] is None
    assert mttr_data["mttr_formatted"] is None

    summary_res = client.get("/api/v1/metrics/summary", headers=auth_headers)
    assert summary_res.status_code == 200
    summary_data = summary_res.json()
    assert summary_data["total_incidents"] == 1
    assert summary_data["mtta_seconds"] is None
    assert summary_data["mttr_seconds"] is None


def test_mttr_and_mtta_calculation_accuracy_and_filters(
    client: TestClient,
    auth_headers: dict[str, str],
    db_session: Session,
) -> None:
    """Verify exact MTTR and MTTA calculation across multiple incidents and filters."""
    base_time = datetime(2026, 1, 10, 12, 0, 0, tzinfo=UTC)

    # Incident 1: Critical on auth-service
    # MTTA = 15m (900s), MTTR = 2h 15m (8100s)
    inc1 = Incident(
        title="OAuth token signing latency spike",
        severity=SeverityEnum.CRITICAL,
        service="auth-service",
        status=StatusEnum.RESOLVED,
        detected_at=base_time,
        acknowledged_at=base_time + timedelta(minutes=15),
        resolved_at=base_time + timedelta(hours=2, minutes=15),
    )

    # Incident 2: High on auth-service
    # MTTA = 5m (300s), MTTR = 45m (2700s)
    inc2 = Incident(
        title="Redis session cache eviction storm",
        severity=SeverityEnum.HIGH,
        service="auth-service",
        status=StatusEnum.RESOLVED,
        detected_at=base_time + timedelta(hours=3),
        acknowledged_at=base_time + timedelta(hours=3, minutes=5),
        resolved_at=base_time + timedelta(hours=3, minutes=45),
    )

    # Incident 3: Medium on notification-service (Acknowledged, NOT resolved)
    # MTTA = 10m (600s), excluded from MTTR
    inc3 = Incident(
        title="Webhook delivery queue backlog",
        severity=SeverityEnum.MEDIUM,
        service="notification-service",
        status=StatusEnum.ACKNOWLEDGED,
        detected_at=base_time + timedelta(hours=4),
        acknowledged_at=base_time + timedelta(hours=4, minutes=10),
        resolved_at=None,
    )

    db_session.add_all([inc1, inc2, inc3])
    db_session.commit()

    # Overall MTTR across inc1 (8100s) and inc2 (2700s) -> average = 5400s ("1h 30m")
    mttr_res = client.get("/api/v1/metrics/mttr", headers=auth_headers)
    assert mttr_res.status_code == 200
    mttr_body = mttr_res.json()
    assert mttr_body["resolved_count"] == 2
    assert mttr_body["mttr_seconds"] == 5400
    assert mttr_body["mttr_formatted"] == "1h 30m"

    # Filtered by severity=critical -> only inc1 (8100s = "2h 15m")
    crit_res = client.get(
        "/api/v1/metrics/mttr",
        headers=auth_headers,
        params={"severity": "critical", "service": "auth-service"},
    )
    assert crit_res.status_code == 200
    crit_body = crit_res.json()
    assert crit_body["resolved_count"] == 1
    assert crit_body["mttr_seconds"] == 8100
    assert crit_body["mttr_formatted"] == "2h 15m"

    # Filtered by service with no resolved incidents -> null
    notif_res = client.get(
        "/api/v1/metrics/mttr",
        headers=auth_headers,
        params={"service": "notification-service"},
    )
    assert notif_res.status_code == 200
    assert notif_res.json()["mttr_seconds"] is None

    # Summary endpoint: MTTA across inc1 (900s), inc2 (300s), inc3 (600s) -> average = 600s ("10m")
    summary_res = client.get("/api/v1/metrics/summary", headers=auth_headers)
    assert summary_res.status_code == 200
    summary = summary_res.json()
    assert summary["total_incidents"] == 3
    assert summary["by_status"] == {"open": 0, "acknowledged": 1, "resolved": 2}
    assert summary["by_severity"] == {"critical": 1, "high": 1, "medium": 1, "low": 0}
    assert summary["mtta_seconds"] == 600
    assert summary["mtta_formatted"] == "10m"
    assert summary["mttr_seconds"] == 5400
    assert summary["mttr_formatted"] == "1h 30m"
