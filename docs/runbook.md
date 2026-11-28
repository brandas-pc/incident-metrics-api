# Operational Runbook — `incident-metrics-api`

> **Bilingual Reference (EN / PT-BR):** Standard operating procedures for diagnosing and resolving production alerts on `incident-metrics-api`.

---

## 1. Alert: `APIReadinessProbeFailing` (`/health/ready` returning HTTP 503)

### Symptoms / Sintomas
- Kubernetes marks one or more pods as `0/1 Ready`; `/health/ready` returns:
  ```json
  {"detail": {"code": "DATABASE_UNAVAILABLE", "message": "Database connection check failed."}}
  ```
- **PT-BR:** Pods removidos do endpoint do Service porque o banco PostgreSQL não respondeu ao `SELECT 1`.

### Diagnosis Steps / Diagnóstico
1. Verify pod logs for structured JSON errors:
   ```bash
   kubectl -n incident-metrics logs -l app.kubernetes.io/name=incident-metrics-api --tail=50
   ```
2. Verify PostgreSQL connectivity and credentials:
   ```bash
   kubectl -n incident-metrics get secret incident-metrics-secret -o yaml
   ```
3. Check if `/health/live` is still returning `200 OK`:
   ```bash
   kubectl -n incident-metrics exec deploy/incident-metrics-api -- python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health/live').read())"
   ```

### Remediation / Mitigação
- If PostgreSQL restarted or rotated credentials, update `incident-metrics-secret` and trigger a zero-downtime rollout:
  ```bash
  kubectl -n incident-metrics rollout restart deployment/incident-metrics-api
  ```
- Remember: `pool_pre_ping=True` is enabled on SQLAlchemy, so once PostgreSQL recovers, existing pods automatically discard stale connections on the next request without needing a pod restart.

---

## 2. Alert: `HighHTTPErrorRate` (HTTP 4xx/5xx > 5% over 5m)

### Symptoms / Sintomas
- Grafana panel **HTTP 4xx/5xx Error Rate (%)** exceeds 5%.

### Diagnosis Steps / Diagnóstico
1. Breakdown status codes in Prometheus:
   ```promql
   sum by (status, path) (rate(http_requests_total{status=~"4..|5.."}[5m]))
   ```
2. Correlate with structured logs using `request_id`:
   - `401 UNAUTHORIZED`: Consumer is sending an expired or missing `X-API-Key`.
   - `409 INVALID_STATE_TRANSITION`: Automation script attempting to acknowledge an already resolved incident.
   - `429 RATE_LIMIT_EXCEEDED`: Client exceeded `RATE_LIMIT_PER_MINUTE`.

---

## 3. Database Schema Migration Procedure (Alembic)

### Standard Rollout / Aplicação de Migration
```bash
# 1. Verify current migration head
alembic current

# 2. Apply pending migrations
alembic upgrade head
```

### Rollback Procedure / Reversão
```bash
# Revert the last migration step
alembic downgrade -1
```
