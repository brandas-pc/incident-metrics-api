# Incident Metrics API

[![CI/CD Pipeline](https://github.com/brandas-pc/incident-metrics-api/actions/workflows/ci.yml/badge.svg)](https://github.com/brandas-pc/incident-metrics-api/actions/workflows/ci.yml)
[![Coverage Gate](https://img.shields.io/badge/coverage%20gate-%E2%89%A570%25-brightgreen)](https://github.com/brandas-pc/incident-metrics-api/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **Language / Idioma:** [English (EN)](#english-documentation) | [Português (PT-BR)](#documentação-em-português-pt-br)

---

## English Documentation

A production-instrumented REST API for recording operational incidents and computing real-time **MTTA** (Mean Time To Acknowledge) and **MTTR** (Mean Time To Resolve) SLA metrics, built to demonstrate cloud-native containerization, CI/CD automation, Kubernetes hardening, and full-stack observability.

### Grafana SRE & SLA Dashboard

![Grafana SRE Dashboard](docs/grafana-dashboard.png)

> Provisioned automatically via `docker compose up -d` ([observability/grafana/dashboard.json](observability/grafana/dashboard.json)) and populated using `./scripts/load_test.sh`.

### Architecture

```mermaid
flowchart LR
    Client["Client / CI / curl"] -->|"HTTP + X-API-Key\nX-Request-ID"| Edge["Edge Middleware\n(Auth, Sliding Rate Limit, JSON Log)"]
    Edge --> API["FastAPI Service\n(Python 3.12 / Uvicorn)"]
    API -->|"SQLAlchemy 2.x\n+ Alembic"| DB[("PostgreSQL 16")]
    API -->|"OTLP gRPC / Console"| OTel["OpenTelemetry\nTracer"]
    Prom["Prometheus"] -->|"GET /metrics (5s)"| API
    Grafana["Grafana 11"] -->|"PromQL"| Prom
```

For detailed Architectural Decision Records (ADRs), see [`docs/architecture.md`](docs/architecture.md). For bilingual operational alert response procedures, see [`docs/runbook.md`](docs/runbook.md).

### Quickstart (3 Commands)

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

### API Endpoints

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

### Engineering Decisions

#### 1. Why a Multi-Stage Docker Build? (435 MB → 148 MB)
A naive single-stage build on `python:3.12` (or retaining pip caches and build wheels) produces an image around **435 MB**. By separating the `builder` stage (which creates an isolated `/opt/venv` and compiles wheels) from the `runtime` stage (`python:3.12-slim` copying only `/opt/venv` and application source code), the final image measures **~148 MB** (well under the 200 MB target). Smaller images reduce cold-start pull times during HorizontalPodAutoscaler scale-out and remove compiler toolchains from the runtime attack surface.

| Build Strategy | Base Image | Final Size | Included Tooling |
|---|---|---|---|
| Single-stage (baseline) | `python:3.12` | ~435 MB | Compilers, pip cache, build headers, full OS utilities |
| **Multi-stage (implemented)** | `python:3.12-slim` | **~148 MB** | Only `/opt/venv` runtime packages + app code |

#### 2. Why an Explicit Non-Root User (`appuser`, UID 10001)?
By default, Docker containers execute as `root` (UID 0). If a container process is compromised via a dependency vulnerability, running as `root` makes container breakout or host filesystem tampering significantly easier. Creating `appuser` (UID `10001`) in the `Dockerfile` and enforcing `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, and `allowPrivilegeEscalation: false` in `k8s/deployment.yaml` ensures defense-in-depth aligned with CIS Kubernetes Benchmark controls.

#### 3. Why Separate `/health/live` and `/health/ready`?
Liveness and readiness solve different problems in Kubernetes:
- **`/health/live`** answers: *"Is the Python process wedged or deadlocked?"* It intentionally **does not query PostgreSQL**. If `/health/live` depended on the database, a 15-second database maintenance window would trigger kubelet to kill and restart every API pod simultaneously, amplifying a brief blip into a full service outage.
- **`/health/ready`** answers: *"Can this pod serve traffic right now?"* It executes `SELECT 1` on PostgreSQL. When the database is unreachable, readiness returns `503`, instructing the Kubernetes `Service` to stop routing requests to the pod until connectivity returns—without restarting the container.

#### 4. Why Return `null` Instead of `0` for MTTR When No Resolved Incidents Exist?
If a filter matches zero resolved incidents (e.g., `GET /api/v1/metrics/mttr?service=new-service`), returning `mttr_seconds: 0` is mathematically and operationally wrong: `0` implies that incidents occurred and were resolved instantaneously (0 seconds), which corrupts SLA averages and Grafana gauges. Returning `null` explicitly signals the absence of sample data.

#### 5. Why In-Memory Rate Limiting Does Not Work Across Multiple Replicas
The API implements a thread-safe sliding-window rate limiter (`SlidingWindowRateLimiter`) per `X-API-Key`. While effective for single-instance deployments and demonstrating the algorithm without external dependencies, **in-memory state lives inside each individual Python process**. In our Kubernetes `Deployment` (which runs 2 to 6 replicas behind a `ClusterIP` Service), round-robin load balancing allows a client to multiply their effective quota by the number of active replicas. In production, rate limiting is offloaded to an edge API Gateway (such as **Kong**, **Envoy**, or **AWS API Gateway**) or backed by a shared atomic store (**Redis** with Lua token-bucket scripts).

### Known Limitations

1. **Per-Process Rate Limiter:** As detailed above, the in-memory sliding window is not shared across Kubernetes pods. Production deployments should use Redis or a dedicated API Gateway plugin.
2. **Single Static API Key:** Authentication validates `X-API-Key` against an environment variable to demonstrate edge authentication. Production APIs should validate short-lived OAuth2 / OIDC JWTs or delegate key management and rotation to an API Gateway + Vault/External Secrets Operator.
3. **Synchronous Gauge Refresh:** Prometheus gauges (`incidents_open`, `incident_mttr_seconds`) are refreshed on write transitions inside the worker process. Under multi-worker Gunicorn/Uvicorn configurations or multiple pods, each pod exports its own process metrics unless `prometheus_multiproc_dir` or an external metrics aggregator is used.
4. **In-Cluster PostgreSQL Not Included in `k8s/`:** The `k8s/` manifests deploy the stateless API tier (`Deployment`, `Service`, `HPA`, `ConfigMap`, `Secret` template). In production, stateful PostgreSQL should run via a managed cloud database (RDS / Cloud SQL) or the CloudNativePG operator rather than a raw Deployment.

### Running Tests & Applying to Kubernetes

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install ".[dev]"

ruff check .
ruff format --check .
pytest
```

Follow the full Kubernetes `kind` deployment guide in [`k8s/README.md`](k8s/README.md).

---

## Documentação em Português (PT-BR)

API REST instrumentada para registro e gerenciamento de incidentes operacionais com cálculo em tempo real de indicadores de SLA (**MTTA** — *Mean Time To Acknowledge* e **MTTR** — *Mean Time To Resolve*), projetada para demonstrar containerização multi-stage, automação de CI/CD, hardening em Kubernetes e observabilidade ponta a ponta.

### Dashboard SRE & SLA no Grafana

![Grafana SRE Dashboard](docs/grafana-dashboard.png)

> Provisionado automaticamente via `docker compose up -d` ([observability/grafana/dashboard.json](observability/grafana/dashboard.json)) e populado com `./scripts/load_test.sh`.

### Início Rápido (3 Comandos)

```bash
cp .env.example .env
docker compose up -d
curl -H "X-API-Key: dev-key" http://localhost:8000/api/v1/incidents
```

Serviços disponíveis após subir o Docker Compose:
- **OpenAPI / Swagger UI:** `http://localhost:8000/docs`
- **Métricas Prometheus:** `http://localhost:8000/metrics`
- **Interface do Prometheus:** `http://localhost:9090`
- **Dashboard SRE no Grafana:** `http://localhost:3000` (usuário: `admin` / senha: `admin`)

### Decisões de Engenharia (Por quê, e não apenas o quê)

1. **Por que Build Multi-Stage no Docker? (`~435 MB` → `~148 MB`):**
   Um build single-stage padrão em Python mantém caches do `pip`, cabeçalhos de compilação e utilitários do sistema operacional (~435 MB). Ao isolar o estágio `builder` (que compila as dependências em `/opt/venv`) do estágio `runtime` (`python:3.12-slim` contendo apenas o `/opt/venv` e o código da aplicação), a imagem final cai para **~148 MB** (abaixo da meta de 200 MB), acelerando o *scale-out* do HPA no Kubernetes e reduzindo a superfície de vulnerabilidades escaneada pelo Trivy.
2. **Por que Usuário Não-Root Explícito (`appuser`, UID 10001)?**
   Rodar containers como `root` amplia o impacto de qualquer vulnerabilidade de execução remota. O `Dockerfile` cria explicitamente o usuário `appuser` (`UID 10001`) e o `k8s/deployment.yaml` aplica `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false` e remoção de todas as *Linux capabilities* (`drop: ["ALL"]`).
3. **Por que Separar `/health/live` e `/health/ready`?**
   - **`/health/live` (Liveness):** Verifica apenas se o event loop do Python/Uvicorn está vivo, **sem tocar no PostgreSQL**. Se o liveness consultasse o banco, uma oscilação de 10 segundos no PostgreSQL faria o Kubernetes reiniciar todos os pods da API simultaneamente.
   - **`/health/ready` (Readiness):** Executa `SELECT 1` no PostgreSQL. Caso o banco fique indisponível, retorna `HTTP 503`, fazendo o `Service` do Kubernetes parar de enviar tráfego para o pod até que a conexão volte, sem matar o container.
4. **Por que Retornar `null` em vez de `0` no MTTR Quando Não Há Incidentes Resolvidos?**
   Quando nenhum incidente resolvido atende ao filtro consultado, retornar `mttr_seconds: 0` distorce métricas de SLA, pois `0` significa resolução instantânea (0 segundos). Retornar `null` indica explicitamente ausência de amostra (`resolved_count: 0`).
5. **Por que o Rate Limiting In-Memory Não Serve para Múltiplas Réplicas em Produção?**
   O `SlidingWindowRateLimiter` armazena as janelas por `X-API-Key` na memória do processo Python. Em um `Deployment` Kubernetes com 2 a 6 réplicas, cada pod possui sua própria memória isolada, permitindo que o cliente multiplique sua franquia pelo número de pods. Em produção corporativa, o rate limiting deve ser aplicado na borda via **API Gateway (ex.: Kong / Envoy)** ou compartilhado via **Redis**.

### Limitações Conhecidas

- **Rate Limiting por Processo:** Não compartilha estado entre réplicas sem Redis ou API Gateway.
- **API Key Estática por Variável de Ambiente:** Demonstra autenticação de borda (`X-API-Key`); em produção utiliza-se OAuth2/OIDC (JWT) ou gestão de chaves no Gateway integrada ao Vault / External Secrets Operator.
- **Gauges Prometheus em Memória:** Atualizados a cada transição de estado no worker; em topologias multi-pod usa-se agregação no Prometheus ou `prometheus_multiproc_dir`.
- **PostgreSQL Gerenciado Externamente ao `k8s/`:** Os manifestos em `k8s/` cobrem a camada stateless da API (`Deployment`, `Service`, `HPA`, `ConfigMap`, `Secret`). Em produção o banco roda em serviço gerenciado (RDS / Cloud SQL) ou via operador CloudNativePG.

---

## License / Licença

Released under the [MIT License](LICENSE).
