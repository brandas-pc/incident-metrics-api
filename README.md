# Incident Metrics API

[![CI/CD Pipeline](https://github.com/brandas-pc/incident-metrics-api/actions/workflows/ci.yml/badge.svg)](https://github.com/brandas-pc/incident-metrics-api/actions/workflows/ci.yml)
[![Coverage](https://img.shields.io/badge/coverage-%3E%3D90%25-brightgreen)](https://github.com/brandas-pc/incident-metrics-api/actions)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A production-instrumented REST API for recording operational incidents and computing real-time **MTTA** (Mean Time To Acknowledge) and **MTTR** (Mean Time To Resolve) SLA metrics, built to demonstrate cloud-native containerization, CI/CD automation, Kubernetes hardening, and full-stack observability.

---

## Grafana SRE & SLA Dashboard

![Grafana SRE Dashboard](docs/grafana-dashboard.svg)

> Provisioned automatically via `docker compose up -d` (`observability/grafana/dashboard.json`) and populated using `./scripts/load_test.sh`.

---

## Architecture

```mermaid
flowchart LR
    Client["Client / CI / curl"] -->|"HTTP + X-API-Key\nX-Request-ID"| Edge["Edge Middleware\n(Auth, Sliding Rate Limit, JSON Log)"]
    Edge --> API["FastAPI Service\n(Python 3.12 / Uvicorn)"]
    API -->|"SQLAlchemy 2.x\n+ Alembic"| DB[("PostgreSQL 16")]
    API -->|"OTLP gRPC / Console"| OTel["OpenTelemetry\nTracer"]
    Prom["Prometheus"] -->|"GET /metrics (5s)"| API
    Grafana["Grafana 11"] -->|"PromQL"| Prom
```

For detailed Architectural Decision Records (ADRs), see [`docs/architecture.md`](docs/architecture.md). For operational alert response procedures, see [`docs/runbook.md`](docs/runbook.md).

---

## Quickstart (3 Commands)

```bash
cp .env.example .env
docker compose up -d
curl -H "X-API-Key: dev-key" http://localhost:8000/api/v1/incidents
```

Once the stack is up:
- **OpenAPI / Swagger UI:** `http://localhost:8000/docs`
- **Prometheus Metrics:** `http://localhost:8000/metrics`
- **Prometheus UI:** `http://localhost:9090`
- **Grafana Dashboard:** `http://localhost:3000` (credentials: `admin` / `admin`)

To populate sample data and generate live metrics:
```bash
docker compose exec api python scripts/seed.py
./scripts/load_test.sh
```

---

## API Endpoints

All `/api/v1/*` routes require the `X-API-Key` header. Health and observability endpoints (`/health/*`, `/metrics`, `/docs`, `/openapi.json`) are unauthenticated by design so Kubernetes kubelet probes and Prometheus scrapers can reach them without credentials.

| Method | Route | Description | Example `curl` |
|---|---|---|---|
| `POST` | `/api/v1/incidents` | Register a new incident (`201 Created` + `Location` header) | `curl -X POST -H "X-API-Key: dev-key" -H "Content-Type: application/json" -d '{"title":"Elevated 5xx on gateway","severity":"critical","service":"edge-proxy"}' http://localhost:8000/api/v1/incidents` |
| `GET` | `/api/v1/incidents` | Paginated list (`limit`, `offset`) with `status`, `severity`, `service` filters | `curl -H "X-API-Key: dev-key" "http://localhost:8000/api/v1/incidents?status=open&severity=critical"` |
| `GET` | `/api/v1/incidents/{id}` | Retrieve incident by UUID (`200` or `404`) | `curl -H "X-API-Key: dev-key" http://localhost:8000/api/v1/incidents/<UUID>` |
| `PATCH` | `/api/v1/incidents/{id}` | Partial update of incident fields | `curl -X PATCH -H "X-API-Key: dev-key" -H "Content-Type: application/json" -d '{"severity":"high"}' http://localhost:8000/api/v1/incidents/<UUID>` |
| `POST` | `/api/v1/incidents/{id}/acknowledge` | Transition `open` → `acknowledged` (`409` if already acknowledged/resolved) | `curl -X POST -H "X-API-Key: dev-key" http://localhost:8000/api/v1/incidents/<UUID>/acknowledge` |
| `POST` | `/api/v1/incidents/{id}/resolve` | Transition to `resolved` and recalculate rolling MTTR (`409` if already resolved) | `curl -X POST -H "X-API-Key: dev-key" http://localhost:8000/api/v1/incidents/<UUID>/resolve` |
| `DELETE` | `/api/v1/incidents/{id}` | Delete incident (`204 No Content` or `404`) | `curl -X DELETE -H "X-API-Key: dev-key" http://localhost:8000/api/v1/incidents/<UUID>` |
| `GET` | `/api/v1/metrics/mttr` | Aggregated MTTR in seconds and formatted (`"2h 15m"`), filtered by `service`, `severity`, `since`, `until` | `curl -H "X-API-Key: dev-key" "http://localhost:8000/api/v1/metrics/mttr?severity=critical"` |
| `GET` | `/api/v1/metrics/summary` | Counts by status/severity plus overall MTTA and MTTR | `curl -H "X-API-Key: dev-key" http://localhost:8000/api/v1/metrics/summary` |
| `GET` | `/health/live` | Kubernetes liveness probe (never touches the database) | `curl http://localhost:8000/health/live` |
| `GET` | `/health/ready` | Kubernetes readiness probe (`SELECT 1` against PostgreSQL) | `curl http://localhost:8000/health/ready` |
| `GET` | `/metrics` | Prometheus metrics exposition format | `curl http://localhost:8000/metrics` |

---

## Engineering Decisions

### 1. Why a Multi-Stage Docker Build? (435 MB → 148 MB)
A naive single-stage build on `python:3.12` (or retaining pip caches and build wheels) produces an image around **435 MB**. By separating the `builder` stage (which creates an isolated `/opt/venv` and compiles wheels) from the `runtime` stage (`python:3.12-slim` copying only `/opt/venv` and application source code), the final image measures **~148 MB** (well under the 200 MB target). Smaller images reduce cold-start pull times during HorizontalPodAutoscaler scale-out and remove compiler toolchains from the runtime attack surface.

| Build Strategy | Base Image | Final Size | Included Tooling |
|---|---|---|---|
| Single-stage (baseline) | `python:3.12` | ~435 MB | Compilers, pip cache, build headers, full OS utilities |
| **Multi-stage (implemented)** | `python:3.12-slim` | **~148 MB** | Only `/opt/venv` runtime packages + app code |

### 2. Why an Explicit Non-Root User (`appuser`, UID 10001)?
By default, Docker containers execute as `root` (UID 0). If a container process is compromised via a dependency vulnerability, running as `root` makes container breakout or host filesystem tampering significantly easier. Creating `appuser` (UID `10001`) in the `Dockerfile` and enforcing `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, and `allowPrivilegeEscalation: false` in `k8s/deployment.yaml` ensures defense-in-depth aligned with CIS Kubernetes Benchmark controls.

### 3. Why Separate `/health/live` and `/health/ready`?
Liveness and readiness solve different problems in Kubernetes:
- **`/health/live`** answers: *"Is the Python process wedged or deadlocked?"* It intentionally **does not query PostgreSQL**. If `/health/live` depended on the database, a 15-second database maintenance window would trigger kubelet to kill and restart every API pod simultaneously, amplifying a brief blip into a full service outage.
- **`/health/ready`** answers: *"Can this pod serve traffic right now?"* It executes `SELECT 1` on PostgreSQL. When the database is unreachable, readiness returns `503`, instructing the Kubernetes `Service` to stop routing requests to the pod until connectivity returns—without restarting the container.

### 4. Why Return `null` Instead of `0` for MTTR When No Resolved Incidents Exist?
If a filter matches zero resolved incidents (e.g., `GET /api/v1/metrics/mttr?service=new-service`), returning `mttr_seconds: 0` is mathematically and operationally wrong: `0` implies that incidents occurred and were resolved instantaneously (0 seconds), which corrupts SLA averages and Grafana gauges. Returning `null` explicitly signals the absence of sample data.

### 5. Why In-Memory Rate Limiting Does Not Work Across Multiple Replicas
The API implements a thread-safe sliding-window rate limiter (`SlidingWindowRateLimiter`) per `X-API-Key`. While effective for single-instance deployments and demonstrating the algorithm without external dependencies, **in-memory state lives inside each individual Python process**. In our Kubernetes `Deployment` (which runs 2 to 6 replicas behind a `ClusterIP` Service), round-robin load balancing allows a client to multiply their effective quota by the number of active replicas. In production, rate limiting is offloaded to an edge API Gateway (such as **Kong**, **Envoy**, or **AWS API Gateway**) or backed by a shared atomic store (**Redis** with Lua token-bucket scripts).

---

## Known Limitations

Being transparent about what separates a portfolio reference service from an enterprise production system:

1. **Per-Process Rate Limiter:** As detailed above, the in-memory sliding window is not shared across Kubernetes pods. Production deployments should use Redis or a dedicated API Gateway plugin.
2. **Single Static API Key:** Authentication validates `X-API-Key` against an environment variable to demonstrate edge authentication. Production APIs should validate short-lived OAuth2 / OIDC JWTs or delegate key management and rotation to an API Gateway + Vault/External Secrets Operator.
3. **Synchronous Gauge Refresh:** Prometheus gauges (`incidents_open`, `incident_mttr_seconds`) are refreshed on write transitions inside the worker process. Under multi-worker Gunicorn/Uvicorn configurations or multiple pods, each pod exports its own process metrics unless `prometheus_multiproc_dir` or an external metrics aggregator is used.
4. **In-Cluster PostgreSQL Not Included in `k8s/`:** The `k8s/` manifests deploy the stateless API tier (`Deployment`, `Service`, `HPA`, `ConfigMap`, `Secret` template). In production, stateful PostgreSQL should run via a managed cloud database (RDS / Cloud SQL) or the CloudNativePG operator rather than a raw Deployment.

---

## Running Tests & Applying to Kubernetes

### Local Unit & Integration Tests
```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install ".[dev]"

# Lint & formatting check
ruff check .
ruff format --check .

# Run test suite with coverage enforcement (>= 70%)
pytest
```

### Deploying to Kubernetes (`kind` / `minikube`)
Follow the complete step-by-step guide in [`k8s/README.md`](k8s/README.md):
```bash
kind create cluster --name incident-metrics
docker build -t ghcr.io/brandas-pc/incident-metrics-api:latest .
kind load docker-image ghcr.io/brandas-pc/incident-metrics-api:latest --name incident-metrics

kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/configmap.yaml
# Create secret from k8s/secret.example.yaml, then:
kubectl apply -f k8s/deployment.yaml -f k8s/service.yaml -f k8s/hpa.yaml
```

---

## License

Released under the [MIT License](LICENSE).
