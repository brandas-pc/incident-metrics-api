"""Seed script that populates the database with realistic operational incidents for demos."""

from datetime import UTC, datetime, timedelta

from app.database import SessionLocal
from app.metrics import refresh_prometheus_gauges
from app.models import Incident, SeverityEnum, StatusEnum


def seed_incidents() -> None:
    """Insert a representative batch of resolved, acknowledged, and open operational incidents."""
    now = datetime.now(UTC)

    sample_records = [
        Incident(
            title="Elevated TLS handshake latency on edge ingress controller",
            description="Synthetic probes reported p95 TLS handshake above 450ms in eu-central-1.",
            severity=SeverityEnum.CRITICAL,
            service="edge-gateway",
            status=StatusEnum.RESOLVED,
            detected_at=now - timedelta(hours=18),
            acknowledged_at=now - timedelta(hours=17, minutes=52),
            resolved_at=now - timedelta(hours=16, minutes=30),
        ),
        Incident(
            title="PostgreSQL read-replica replication lag above 30 seconds",
            description="Heavy batch analytics query delayed WAL replay on replica-02.",
            severity=SeverityEnum.HIGH,
            service="inventory-db",
            status=StatusEnum.RESOLVED,
            detected_at=now - timedelta(hours=12),
            acknowledged_at=now - timedelta(hours=11, minutes=48),
            resolved_at=now - timedelta(hours=10, minutes=15),
        ),
        Incident(
            title="OAuth2 token introspection cache miss surge",
            description="Redis cache node restart triggered cold cache misses against IDP.",
            severity=SeverityEnum.HIGH,
            service="identity-provider",
            status=StatusEnum.RESOLVED,
            detected_at=now - timedelta(hours=8),
            acknowledged_at=now - timedelta(hours=7, minutes=55),
            resolved_at=now - timedelta(hours=7, minutes=10),
        ),
        Incident(
            title="Dead-letter queue messages accumulating on order-events",
            description="Consumer group reported schema deserialization warnings on v2 payload.",
            severity=SeverityEnum.MEDIUM,
            service="event-dispatcher",
            status=StatusEnum.RESOLVED,
            detected_at=now - timedelta(hours=5),
            acknowledged_at=now - timedelta(hours=4, minutes=40),
            resolved_at=now - timedelta(hours=3, minutes=20),
        ),
        Incident(
            title="Webhook callback retries spiking for external telemetry sink",
            description="Downstream partner endpoint returning intermittent HTTP 502 responses.",
            severity=SeverityEnum.MEDIUM,
            service="webhook-worker",
            status=StatusEnum.ACKNOWLEDGED,
            detected_at=now - timedelta(hours=2),
            acknowledged_at=now - timedelta(hours=1, minutes=45),
            resolved_at=None,
        ),
        Incident(
            title="Disk usage reached 82% on audit-log archival volume",
            description="Log rotation cron job pending execution on secondary storage mount.",
            severity=SeverityEnum.LOW,
            service="audit-archiver",
            status=StatusEnum.OPEN,
            detected_at=now - timedelta(minutes=45),
            acknowledged_at=None,
            resolved_at=None,
        ),
    ]

    with SessionLocal() as db:
        db.add_all(sample_records)
        db.commit()
        refresh_prometheus_gauges(db)
        print(f"Seeded {len(sample_records)} sample operational incidents.")


if __name__ == "__main__":
    seed_incidents()
