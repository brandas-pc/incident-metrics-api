# Incident Metrics API

[![CI/CD Pipeline](https://github.com/brandas-pc/incident-metrics-api/actions/workflows/ci.yml/badge.svg)](https://github.com/brandas-pc/incident-metrics-api/actions/workflows/ci.yml)
[![Coverage Gate](https://img.shields.io/badge/coverage%20gate-%E2%89%A570%25-brightgreen)](https://github.com/brandas-pc/incident-metrics-api/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **Language / Idioma:** [English (EN)](#english-documentation) | [Português (PT-BR)](#documentação-em-português-pt-br)

---

## English Documentation

A production-instrumented REST API for recording operational incidents and computing real-time **MTTA** (Mean Time To Acknowledge) and **MTTR** (Mean Time To Resolve) SLA metrics, fronted by **Kong API Gateway (DB-less mode)** and built to demonstrate cloud-native containerization, CI/CD automation, Kubernetes hardening, and full-stack observability.

### Grafana SRE & SLA Dashboard

![Grafana SRE Dashboard](docs/grafana-dashboard.png)

> Provisioned automatically via `docker compose up -d` ([observability/grafana/dashboard.json](observability/grafana/dashboard.json)) and populated using `./scripts/load_test.sh`. Displays both application SLA metrics and Kong API Gateway edge telemetry.

### Architecture

```mermaid
flowchart LR
    Client["Client / CI / curl"] -->|"HTTP :8080\nX-API-Key"| Kong["Kong Gateway 3.8 (DB-less)\n(key-auth, rate-limiting,\nCORS, correlation-id)"]
    Kong -->|"Internal network :8000\nX-Request-ID"| API["FastAPI Service\n(Python 3.12 / Uvicorn)"]
    API -->|"SQLAlchemy 2.x\n+ Alembic"| DB[("PostgreSQL 16")]
    API -->|"OTLP gRPC / Console"| OTel["OpenTelemetry\nTracer"]
    Prom["Prometheus"] -->|"GET :8100/metrics"| Kong
    Prom -->|"GET :8000/metrics"| API
    Grafana["Grafana 11"] -->|"PromQL"| Prom
```

For detailed Architectural Decision Records (ADRs)—including **ADR-006: Why rate limiting moved to the edge gateway**—see [`docs/architecture.md`](docs/architecture.md). For bilingual operational alert response procedures, see [`docs/runbook.md`](docs/runbook.md).

### Quickstart (3 Commands)

All external traffic enters through **Kong Gateway on host port `8080`** (which proxies to Kong's internal port `8000` and forwards to `api:8000` over the private Compose network; the FastAPI container does not expose a host port directly):

```bash
cp .env.example .env
docker compose up -d
curl -H "X-API-Key: dev-key" http://localhost:8080/api/v1/incidents
```

Once the stack is up:
- **Kong Gateway Proxy (Public Entrypoint):** `http://localhost:8080`
- **OpenAPI / Swagger UI (via Kong):** `http://localhost:8080/docs`
- **Kong Status & Prometheus Metrics:** `http://localhost:8100/metrics`
- **Prometheus UI:** `http://localhost:9090`
- **Grafana Dashboard:** `http://localhost:3000` (credentials: `admin` / `admin`)

To populate sample data and generate live metrics through the gateway:
```bash
docker compose exec api python scripts/seed.py
./scripts/load_test.sh
```

To verify **Kong edge rate limiting (60 req/min)** in action and observe `429 Too Many Requests` returned directly by the gateway:
```bash
for i in $(seq 1 65); do
  curl -s -o /dev/null -w "%{http_code} " -H "X-API-Key: dev-key" http://localhost:8080/api/v1/incidents
done
echo ""
```

### API Endpoints (via Kong Gateway `:8080`)

All `/api/v1/*` routes are protected at the edge by Kong's `key-auth`, `rate-limiting` (60 req/min), `cors`, and `request-size-limiting` (1 MB) plugins. Health and observability endpoints (`/health/*`, `/metrics`, `/docs`, `/openapi.json`) are routed by Kong without authentication so probes and Prometheus scrapers can reach them cleanly.

| Method | Route | Description | Example `curl` |
|---|---|---|---|
| `POST` | `/api/v1/incidents` | Register a new incident (`201 Created` + `Location` header) | `curl -X POST -H "X-API-Key: dev-key" -H "Content-Type: application/json" -d '{"title":"Elevated 5xx on gateway","severity":"critical","service":"edge-proxy"}' http://localhost:8080/api/v1/incidents` |
| `GET` | `/api/v1/incidents` | Paginated list (`limit`, `offset`) with `status`, `severity`, `service` filters | `curl -H "X-API-Key: dev-key" "http://localhost:8080/api/v1/incidents?status=open&severity=critical"` |
| `GET` | `/api/v1/incidents/{id}` | Retrieve incident by UUID (`200` or `404`) | `curl -H "X-API-Key: dev-key" http://localhost:8080/api/v1/incidents/<UUID>` |
| `PATCH` | `/api/v1/incidents/{id}` | Partial update of incident fields | `curl -X PATCH -H "X-API-Key: dev-key" -H "Content-Type: application/json" -d '{"severity":"high"}' http://localhost:8080/api/v1/incidents/<UUID>` |
| `POST` | `/api/v1/incidents/{id}/acknowledge` | Transition `open` → `acknowledged` (`409` if already acknowledged/resolved) | `curl -X POST -H "X-API-Key: dev-key" http://localhost:8080/api/v1/incidents/<UUID>/acknowledge` |
| `POST` | `/api/v1/incidents/{id}/resolve` | Transition to `resolved` and recalculate rolling MTTR (`409` if already resolved) | `curl -X POST -H "X-API-Key: dev-key" http://localhost:8080/api/v1/incidents/<UUID>/resolve` |
| `DELETE` | `/api/v1/incidents/{id}` | Delete incident (`204 No Content` or `404`) | `curl -X DELETE -H "X-API-Key: dev-key" http://localhost:8080/api/v1/incidents/<UUID>` |
| `GET` | `/api/v1/metrics/mttr` | Aggregated MTTR in seconds and formatted (`"2h 15m"`), filtered by `service`, `severity`, `since`, `until` | `curl -H "X-API-Key: dev-key" "http://localhost:8080/api/v1/metrics/mttr?severity=critical"` |
| `GET` | `/api/v1/metrics/summary` | Counts by status/severity plus overall MTTA and MTTR | `curl -H "X-API-Key: dev-key" http://localhost:8080/api/v1/metrics/summary` |
| `GET` | `/health/live` | Kubernetes liveness probe (never touches the database) | `curl http://localhost:8080/health/live` |
| `GET` | `/health/ready` | Kubernetes readiness probe (`SELECT 1` against PostgreSQL) | `curl http://localhost:8080/health/ready` |
| `GET` | `/metrics` | Application Prometheus metrics exposition format | `curl http://localhost:8080/metrics` |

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

#### 5. Why Rate Limiting Moved from In-Process Memory to Kong Gateway (DB-less)
Originally, the API relied solely on a thread-safe sliding-window rate limiter (`SlidingWindowRateLimiter`) per `X-API-Key` in Python memory. While effective for single-instance runs, **in-memory state lives inside each individual Python process**—meaning a multi-replica deployment behind round-robin load balancing allowed a client to multiply their quota by the number of active API pods.
To solve this architecturally:
- We placed **Kong Gateway 3.8 in DB-less declarative mode** ([`kong/kong.yml`](kong/kong.yml)) in front of the API, enforcing `key-auth`, `rate-limiting` (60 req/min), `cors`, `request-size-limiting`, and `correlation-id` (`X-Request-ID`) at the edge before traffic reaches the API tier.
- We made the application's internal limiter configurable via `RATE_LIMIT_ENABLED` (default `true` for standalone runs and unit tests; set to `false` in `docker-compose.yml` when fronted by Kong).

### Known Limitations

1. **Multi-Node Kong Rate-Limit State (`policy: local` vs Redis):** Addressing the application's per-process rate-limit limitation via a single Kong Gateway node centralizes quota enforcement across multiple FastAPI replicas. However, **Kong OSS in DB-less mode with `policy: local` still stores counters in the gateway node's memory**. If the Kong gateway tier itself is scaled horizontally across multiple gateway pods, a shared **Redis** backend (`policy: redis`) is required to synchronize counters across gateway instances.
2. **Declarative Static API Key:** Authentication validates `X-API-Key` against a declarative consumer credential in `kong/kong.yml` (and FastAPI middleware) to demonstrate edge key authentication. Enterprise environments should pair Kong with short-lived OAuth2 / OIDC JWT validation or Vault-backed secret injection.
3. **Synchronous Gauge Refresh:** Application Prometheus gauges (`incidents_open`, `incident_mttr_seconds`) are refreshed on write transitions inside the worker process. Under multi-pod topologies, each pod exports its own process metrics unless `prometheus_multiproc_dir` or an external metrics aggregator is used.
4. **Gateway Not Yet in the `k8s/` Path:** Kong is deployed at the edge in the Docker Compose stack only. The `k8s/` manifests currently cover the stateless API tier, where the in-process limiter remains enabled (`RATE_LIMIT_PER_MINUTE: 240`) precisely because no gateway fronts it yet. Fronting the Kubernetes deployment with Kong — via DB-less manifests or the Kong Ingress Controller — is the next step. Stateful PostgreSQL is likewise out of scope for `k8s/`: in production it should run on a managed cloud database (RDS / Cloud SQL) or the CloudNativePG operator.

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

API REST instrumentada para registro e gerenciamento de incidentes operacionais com cálculo em tempo real de indicadores de SLA (**MTTA** — *Mean Time To Acknowledge* e **MTTR** — *Mean Time To Resolve*), protegida na borda pelo **Kong API Gateway (modo DB-less)** e projetada para demonstrar containerização multi-stage, automação de CI/CD, hardening em Kubernetes e observabilidade ponta a ponta.

### Dashboard SRE & SLA no Grafana

![Grafana SRE Dashboard](docs/grafana-dashboard.png)

> Provisionado automaticamente via `docker compose up -d` ([observability/grafana/dashboard.json](observability/grafana/dashboard.json)) e populado com `./scripts/load_test.sh`. Exibe tanto métricas de SLA da aplicação quanto telemetria de borda do Kong API Gateway.

### Início Rápido (3 Comandos)

Todo o tráfego externo entra pelo **Kong Gateway na porta `8080` do host** (que encaminha para `api:8000` pela rede privada do Docker Compose; o container da API não expõe porta diretamente no host):

```bash
cp .env.example .env
docker compose up -d
curl -H "X-API-Key: dev-key" http://localhost:8080/api/v1/incidents
```

Serviços disponíveis após subir o Docker Compose:
- **Proxy Público do Kong Gateway:** `http://localhost:8080`
- **OpenAPI / Swagger UI (via Kong):** `http://localhost:8080/docs`
- **Métricas Prometheus do Kong Status API:** `http://localhost:8100/metrics`
- **Interface do Prometheus:** `http://localhost:9090`
- **Dashboard SRE no Grafana:** `http://localhost:3000` (usuário: `admin` / senha: `admin`)

Para testar o **rate limiting de borda do Kong (60 req/min)** e observar o retorno `429 Too Many Requests` vindo diretamente do gateway:
```bash
for i in $(seq 1 65); do
  curl -s -o /dev/null -w "%{http_code} " -H "X-API-Key: dev-key" http://localhost:8080/api/v1/incidents
done
echo ""
```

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
5. **Por que o Rate Limiting Migrou da Memória da Aplicação para o Kong Gateway (DB-less)?**
   Inicialmente, o `SlidingWindowRateLimiter` rodava apenas na memória do processo Python. Em um `Deployment` com múltiplas réplicas, cada pod possuía seu próprio contador isolado, permitindo que um cliente multiplicasse sua franquia pelo número de pods.
   Para resolver essa limitação arquitetural:
   - Posicionamos o **Kong Gateway 3.8 em modo DB-less declarativo** ([`kong/kong.yml`](kong/kong.yml)) na borda (`:8080`), aplicando `key-auth`, `rate-limiting` (60 req/min), `cors`, `request-size-limiting` e `correlation-id` (`X-Request-ID`) num ponto único antes do balanceamento.
   - Tornamos o limitador interno da aplicação configurável via `RATE_LIMIT_ENABLED` (`true` por padrão para execução standalone e testes; `false` no `docker-compose.yml` quando o Kong está na frente).

### Limitações Conhecidas

- **Estado de Rate Limit em Múltiplas Instâncias do Kong (`policy: local` vs Redis):** Mover o rate limiting da aplicação para um nó do Kong resolve a multiplicação de cota entre réplicas da API. Contudo, **o Kong OSS em modo DB-less com `policy: local` mantém os contadores na memória do nó do gateway**. Caso a própria camada do Kong seja escalada horizontalmente em múltiplos pods, ainda é necessário configurar o plugin com **Redis** (`policy: redis`) para compartilhar estado entre os nós do gateway.
- **API Key Declarativa:** Demonstra autenticação de borda (`X-API-Key`) no Kong e na aplicação; em produção utiliza-se OAuth2/OIDC (JWT) ou rotação automática de credenciais via Vault / External Secrets Operator.
- **Gauges Prometheus em Memória:** Os gauges de negócio da aplicação (`incidents_open`, `incident_mttr_seconds`) são atualizados por processo; em topologias multi-pod usa-se agregação no Prometheus ou `prometheus_multiproc_dir`.
- **Gateway Ainda Fora do Caminho `k8s/`:** O Kong roda na borda apenas no stack do Docker Compose. Os manifestos em `k8s/` cobrem a camada stateless da API, onde o limitador in-process segue habilitado (`RATE_LIMIT_PER_MINUTE: 240`) justamente por ainda não haver gateway à frente. Colocar o Kong à frente do deployment Kubernetes — via manifestos DB-less ou Kong Ingress Controller — é o próximo passo. O PostgreSQL também está fora do escopo de `k8s/`: em produção roda em serviço gerenciado (RDS / Cloud SQL) ou via operador CloudNativePG.

---

## License / Licença

Released under the [MIT License](LICENSE).
