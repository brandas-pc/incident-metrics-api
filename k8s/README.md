# Kubernetes Deployment Guide (`kind` / `minikube`)

This directory contains production-grade Kubernetes manifests for `incident-metrics-api`, configured with:
- **Zero-downtime RollingUpdate** (`maxUnavailable: 0`, `maxSurge: 1`) across 2 replicas
- **Decoupled Health Probes** (`livenessProbe` on `/health/live`, `readinessProbe` on `/health/ready`)
- **Hardened Security Context** (`runAsNonRoot: true`, `UID 10001`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, dropped Linux capabilities)
- **Resource Requests & Limits** + **HorizontalPodAutoscaler** (2 to 6 replicas at 70% CPU utilization)
- **Prometheus Scrape Annotations** on both Pod template and Service

---

## Step-by-Step Validation in `kind`

### 1. Create a local `kind` cluster

```bash
kind create cluster --name incident-metrics
```

### 2. Build and load the container image into `kind`

```bash
docker build -t ghcr.io/brandas-pc/incident-metrics-api:latest .
kind load docker-image ghcr.io/brandas-pc/incident-metrics-api:latest --name incident-metrics
```

### 3. Apply the Namespace and ConfigMap

```bash
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/configmap.yaml
```

### 4. Provision a test PostgreSQL instance and Secret in the cluster

> Never commit `k8s/secret.yaml` to Git (it is excluded via `.gitignore`). Create it locally from `k8s/secret.example.yaml`:

```bash
# Start an ephemeral Postgres 16 pod & service inside the namespace for local validation
kubectl -n incident-metrics run postgres \
  --image=postgres:16-alpine \
  --env="POSTGRES_USER=postgres" \
  --env="POSTGRES_PASSWORD=localdevpass" \
  --env="POSTGRES_DB=incident_metrics" \
  --port=5432 --expose

# Create the runtime secret
kubectl -n incident-metrics create secret generic incident-metrics-secret \
  --from-literal=API_KEY="k8s-dev-key" \
  --from-literal=DATABASE_URL="postgresql+psycopg://postgres:localdevpass@postgres.incident-metrics.svc.cluster.local:5432/incident_metrics"
```

### 5. Run database migrations and deploy the API + HPA

```bash
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml
kubectl apply -f k8s/hpa.yaml

# Run Alembic schema migration from one of the running pods
kubectl -n incident-metrics rollout status deployment/incident-metrics-api
kubectl -n incident-metrics exec deploy/incident-metrics-api -- alembic upgrade head
```

### 6. Port-forward and verify readiness & endpoints

```bash
kubectl -n incident-metrics port-forward svc/incident-metrics-api 8000:80
```

In another terminal:

```bash
curl -i http://localhost:8000/health/live
curl -i http://localhost:8000/health/ready
curl -i -H "X-API-Key: k8s-dev-key" http://localhost:8000/api/v1/metrics/summary
```
