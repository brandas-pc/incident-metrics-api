# Architecture & Technical Decisions / Arquitetura e Decisões Técnicas

> **Language / Idioma:** [🇺🇸 English](#-1-high-level-overview-en) | [🇧🇷 Português (PT-BR)](#-3-visão-geral-da-arquitetura-pt-br)

---

## 🇺🇸 1. High-Level Overview (EN)

`incident-metrics-api` is a stateless Python 3.12+ FastAPI microservice backed by PostgreSQL 16. It exposes RESTful endpoints for recording operational incidents, managing their lifecycle (`open` → `acknowledged` → `resolved`), and computing real-time **MTTA** (Mean Time To Acknowledge) and **MTTR** (Mean Time To Resolve) SLA metrics.

```mermaid
flowchart LR
    Client["Client / CI / curl"] -->|"HTTP + X-API-Key\nX-Request-ID"| Middleware["Edge Middleware\n(Auth, Rate Limit, JSON Log)"]
    Middleware --> FastAPI["FastAPI Routers\n(/api/v1/incidents, /health)"]
    FastAPI -->|"SQLAlchemy 2.x\n+ Alembic"| Postgres[("PostgreSQL 16")]
    FastAPI -->|"OTLP gRPC / Console"| OTel["OpenTelemetry\nCollector / Tracer"]
    Prometheus["Prometheus\nScraper"] -->|"GET /metrics (5s)"| FastAPI
    Grafana["Grafana 11\nSRE Dashboard"] -->|"PromQL"| Prometheus
```

## 2. Key Architectural Decisions (ADRs — EN)

### ADR-001: Multi-Stage Docker Build with Virtualenv Copy
- **Context:** Standard single-stage Python container images retain `pip` cache, wheel build artifacts, and compiler layers, frequently exceeding 420 MB.
- **Decision:** Use a two-stage build (`python:3.12-slim` as `builder` and `runtime`). Dependencies are installed into `/opt/venv` in the builder stage and copied cleanly into the runtime stage.
- **Consequence:** Final image size drops from **~435 MB** (single-stage) to **~148 MB** (multi-stage), reducing pull latency during Kubernetes HorizontalPodAutoscaler scale-out events and minimizing the CVE surface area scanned by Trivy.

### ADR-002: Decoupled Liveness (`/health/live`) and Readiness (`/health/ready`) Probes
- **Context:** If a liveness probe queries PostgreSQL and the database experiences a 10-second failover or network blip, Kubernetes will kill and restart all API pods simultaneously, causing a cascading outage.
- **Decision:**
  - `/health/live` verifies only that the Uvicorn/FastAPI event loop is responsive (`200 OK` without database I/O).
  - `/health/ready` runs `SELECT 1` against PostgreSQL. If the database is unreachable, it returns `503 Service Unavailable`.
- **Consequence:** During transient database blips, Kubernetes removes pods from Service endpoints (`readinessProbe` fails) without restarting the containers (`livenessProbe` passes). Traffic resumes immediately once PostgreSQL recovers.

### ADR-003: Returning `null` Instead of `0` When No Incidents Match MTTR Filter
- **Context:** An arithmetic fallback of `0` when the denominator (`resolved_count`) is zero is a common bug in metrics APIs.
- **Decision:** When zero resolved incidents match the query filter, `mttr_seconds` and `mttr_formatted` return `null` (`None` in Python).
- **Consequence:** Downstream consumers and SLA dashboards never confuse *"no incidents occurred"* with *"incidents were resolved in 0 seconds"*.

### ADR-004: Path Normalization in Prometheus Labels
- **Context:** Including raw UUIDs in the `path` label of `http_requests_total` causes a cardinality explosion in Prometheus (one time-series per incident UUID).
- **Decision:** `_normalize_metric_path()` replaces UUID segments with `{id}` (e.g., `/api/v1/incidents/{id}/resolve`) before recording Prometheus metrics.
- **Consequence:** Bounded time-series cardinality regardless of how many millions of incidents are created.

### ADR-005: Edge Security Context & Read-Only Root Filesystem
- **Context:** Containers running as `root` with writable filesystems allow attackers who exploit an application vulnerability to modify binaries or escalate privileges on the Kubernetes node.
- **Decision:** The container runs as UID/GID `10001` (`appuser`) with `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, and all Linux capabilities dropped (`drop: ["ALL"]`). An ephemeral `emptyDir` volume is mounted at `/tmp`.

---

## 🇧🇷 3. Visão Geral da Arquitetura (PT-BR)

O `incident-metrics-api` é um microsserviço stateless em Python 3.12+ e FastAPI persistido no PostgreSQL 16. Ele expõe endpoints RESTful para registro de incidentes operacionais, controle de transição de estado (`open` → `acknowledged` → `resolved`) e cálculo de **MTTA** e **MTTR** em tempo real.

## 4. Registro de Decisões Arquiteturais (ADRs — PT-BR)

- **ADR-001 (Multi-Stage Build com Virtualenv):** Separa a compilação de pacotes (`/opt/venv` no estágio `builder`) da imagem final `runtime` (`python:3.12-slim`), reduzindo o tamanho de ~435 MB para ~148 MB.
- **ADR-002 (Probes de Liveness e Readiness Desacopladas):** `/health/live` não consulta o banco de dados para evitar reinicializações em cascata de pods durante oscilações de rede; `/health/ready` valida a conexão SQL (`SELECT 1`) e retorna `503` caso o banco esteja indisponível.
- **ADR-003 (MTTR `null` quando não há amostra):** Evita falsos positivos de "resolução em 0 segundos" nos painéis de SLA quando nenhum incidente resolvido corresponde ao filtro.
- **ADR-004 (Normalização de UUIDs nos Labels do Prometheus):** Substitui UUIDs dinâmicos por `/{id}` nos contadores e histogramas HTTP para impedir explosão de cardinalidade no Prometheus.
- **ADR-005 (Hardening de Container e Kubernetes):** Execução como `UID 10001` (`appuser`), filesystem raiz somente-leitura (`readOnlyRootFilesystem: true`) e remoção de todas as capabilities Linux (`drop: ["ALL"]`).
