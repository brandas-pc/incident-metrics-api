"""Integration tests for incident CRUD, lifecycle transitions, health, and security middlewares."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.config import Settings
from app.database import get_db
from app.main import create_app


def test_health_and_metrics_are_public(client: TestClient) -> None:
    """Public observability and probe routes must work without X-API-Key."""
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "alive"}
    assert "X-Request-ID" in live.headers

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "http_requests_total" in metrics.text

    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    assert openapi.json()["info"]["title"] == "Incident Metrics API"


def test_api_key_authentication_required(client: TestClient) -> None:
    """Protected routes must return 401 when X-API-Key is missing or invalid."""
    missing = client.get("/api/v1/incidents")
    assert missing.status_code == 401
    assert missing.json() == {
        "detail": {
            "code": "UNAUTHORIZED",
            "message": "Invalid or missing X-API-Key header.",
        }
    }

    wrong = client.get("/api/v1/incidents", headers={"X-API-Key": "wrong-key"})
    assert wrong.status_code == 401
    assert wrong.json()["detail"]["code"] == "UNAUTHORIZED"


def test_custom_request_id_is_echoed(client: TestClient, auth_headers: dict[str, str]) -> None:
    """If client passes X-Request-ID, the same correlation ID must be echoed back."""
    custom_id = "req-bosch-12345"
    res = client.get(
        "/api/v1/incidents",
        headers={**auth_headers, "X-Request-ID": custom_id},
    )
    assert res.status_code == 200
    assert res.headers["X-Request-ID"] == custom_id


def test_create_get_patch_and_delete_incident(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    """Full CRUD lifecycle test including Location header, filtering, and deletion."""
    detected_at = (datetime.now(UTC) - timedelta(minutes=30)).isoformat()
    create_res = client.post(
        "/api/v1/incidents",
        headers=auth_headers,
        json={
            "title": "Database connection pool exhausted",
            "description": "Primary PostgreSQL pool reached 100% saturation",
            "severity": "critical",
            "service": "orders-api",
            "detected_at": detected_at,
        },
    )
    assert create_res.status_code == 201
    created = create_res.json()
    incident_id = created["id"]
    assert create_res.headers["Location"] == f"/api/v1/incidents/{incident_id}"
    assert created["status"] == "open"
    assert created["acknowledged_at"] is None
    assert created["resolved_at"] is None

    # Fetch by ID
    get_res = client.get(f"/api/v1/incidents/{incident_id}", headers=auth_headers)
    assert get_res.status_code == 200
    assert get_res.json()["title"] == "Database connection pool exhausted"

    # List with filters
    list_res = client.get(
        "/api/v1/incidents",
        headers=auth_headers,
        params={"status": "open", "severity": "critical", "service": "orders-api"},
    )
    assert list_res.status_code == 200
    list_body = list_res.json()
    assert list_body["total"] == 1
    assert list_body["items"][0]["id"] == incident_id

    # Partial update (PATCH)
    patch_res = client.patch(
        f"/api/v1/incidents/{incident_id}",
        headers=auth_headers,
        json={"severity": "high", "title": "DB pool high saturation"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["severity"] == "high"
    assert patch_res.json()["title"] == "DB pool high saturation"

    # Delete
    del_res = client.delete(f"/api/v1/incidents/{incident_id}", headers=auth_headers)
    assert del_res.status_code == 204

    # Confirm 404 after deletion
    not_found = client.get(f"/api/v1/incidents/{incident_id}", headers=auth_headers)
    assert not_found.status_code == 404
    assert not_found.json()["detail"]["code"] == "INCIDENT_NOT_FOUND"


def test_validation_rejects_future_detected_at_and_short_title(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    """Validation errors must return 422 with the consistent detail envelope."""
    future_ts = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    res = client.post(
        "/api/v1/incidents",
        headers=auth_headers,
        json={
            "title": "Valid incident title",
            "severity": "low",
            "service": "billing-worker",
            "detected_at": future_ts,
        },
    )
    assert res.status_code == 422
    assert res.json()["detail"]["code"] == "VALIDATION_ERROR"

    short_title_res = client.post(
        "/api/v1/incidents",
        headers=auth_headers,
        json={
            "title": "ab",
            "severity": "low",
            "service": "billing-worker",
        },
    )
    assert short_title_res.status_code == 422
    assert short_title_res.json()["detail"]["code"] == "VALIDATION_ERROR"


def test_incident_state_transitions_and_409_conflicts(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    """Acknowledge and resolve transitions must succeed once and return 409 on duplicates."""
    create_res = client.post(
        "/api/v1/incidents",
        headers=auth_headers,
        json={
            "title": "TLS certificate expiration warning",
            "severity": "medium",
            "service": "edge-proxy",
        },
    )
    incident_id = create_res.json()["id"]

    # First acknowledge -> 200
    ack_res = client.post(f"/api/v1/incidents/{incident_id}/acknowledge", headers=auth_headers)
    assert ack_res.status_code == 200
    assert ack_res.json()["status"] == "acknowledged"
    assert ack_res.json()["acknowledged_at"] is not None

    # Duplicate acknowledge -> 409 Conflict
    dup_ack = client.post(f"/api/v1/incidents/{incident_id}/acknowledge", headers=auth_headers)
    assert dup_ack.status_code == 409
    assert dup_ack.json()["detail"]["code"] == "INVALID_STATE_TRANSITION"

    # First resolve -> 200
    res_res = client.post(f"/api/v1/incidents/{incident_id}/resolve", headers=auth_headers)
    assert res_res.status_code == 200
    assert res_res.json()["status"] == "resolved"
    assert res_res.json()["resolved_at"] is not None

    # Duplicate resolve -> 409 Conflict
    dup_res = client.post(f"/api/v1/incidents/{incident_id}/resolve", headers=auth_headers)
    assert dup_res.status_code == 409
    assert dup_res.json()["detail"]["code"] == "INVALID_STATE_TRANSITION"

    # Acknowledge after resolved -> 409 Conflict
    ack_after_res = client.post(
        f"/api/v1/incidents/{incident_id}/acknowledge",
        headers=auth_headers,
    )
    assert ack_after_res.status_code == 409
    assert ack_after_res.json()["detail"]["code"] == "INVALID_STATE_TRANSITION"


def test_nonexistent_incident_returns_404(
    client: TestClient,
    auth_headers: dict[str, str],
) -> None:
    """All single-incident routes must return 404 for unknown UUIDs."""
    random_id = uuid.uuid4()
    assert client.get(f"/api/v1/incidents/{random_id}", headers=auth_headers).status_code == 404
    assert client.delete(f"/api/v1/incidents/{random_id}", headers=auth_headers).status_code == 404
    assert (
        client.post(f"/api/v1/incidents/{random_id}/acknowledge", headers=auth_headers).status_code
        == 404
    )
    assert (
        client.post(f"/api/v1/incidents/{random_id}/resolve", headers=auth_headers).status_code
        == 404
    )


def test_rate_limiting_enforces_sliding_window(db_session) -> None:
    """Rate limiter must return 429 once requests per minute exceed the configured threshold."""
    settings = Settings(
        app_name="rate-limit-test",
        api_key="rl-key",
        database_url="sqlite://",
        rate_limit_enabled=True,
        rate_limit_per_minute=2,
    )
    rl_app = create_app(custom_settings=settings)
    rl_app.dependency_overrides[get_db] = lambda: (yield db_session)

    headers = {"X-API-Key": "rl-key"}
    with TestClient(rl_app) as rl_client:
        assert rl_client.get("/api/v1/incidents", headers=headers).status_code == 200
        assert rl_client.get("/api/v1/incidents", headers=headers).status_code == 200
        blocked = rl_client.get("/api/v1/incidents", headers=headers)
        assert blocked.status_code == 429
        assert blocked.json()["detail"]["code"] == "RATE_LIMIT_EXCEEDED"


def test_rate_limiting_bypassed_when_disabled_behind_gateway(db_session) -> None:
    """When RATE_LIMIT_ENABLED=false (fronted by Kong), in-memory rate limit must not trigger."""
    settings = Settings(
        app_name="gateway-fronted-test",
        api_key="gw-key",
        database_url="sqlite://",
        rate_limit_enabled=False,
        rate_limit_per_minute=1,
    )
    gw_app = create_app(custom_settings=settings)
    gw_app.dependency_overrides[get_db] = lambda: (yield db_session)

    headers = {"X-API-Key": "gw-key"}
    with TestClient(gw_app) as gw_client:
        for _ in range(5):
            assert gw_client.get("/api/v1/incidents", headers=headers).status_code == 200
