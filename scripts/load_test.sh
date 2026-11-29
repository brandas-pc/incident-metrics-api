#!/usr/bin/env bash
# ==============================================================================
# Synthetic Load & Metrics Generator
# Creates, acknowledges, resolves, and queries operational incidents so
# Prometheus and the Grafana SRE dashboard display rich, realistic telemetry.
# ==============================================================================
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8080}"
API_KEY="${API_KEY:-dev-key}"
ITERATIONS="${ITERATIONS:-10}"

echo "[load_test] Generating synthetic incident lifecycle traffic against ${BASE_URL} (${ITERATIONS} iterations)..."

SERVICES=("edge-gateway" "identity-provider" "orders-api" "payment-gateway" "telemetry-collector")
SEVERITIES=("critical" "high" "medium" "low")

for i in $(seq 1 "${ITERATIONS}"); do
  SVC=${SERVICES[$((i % ${#SERVICES[@]}))]}
  SEV=${SEVERITIES[$((i % ${#SEVERITIES[@]}))]}

  # 1. Create incident
  CREATE_RESP=$(curl -fsS -X POST "${BASE_URL}/api/v1/incidents" \
    -H "Content-Type: application/json" \
    -H "X-API-Key: ${API_KEY}" \
    -d "{
      \"title\": \"Synthetic incident #${i} on ${SVC}\",
      \"description\": \"Automated load test verifying MTTR and Prometheus instrumentation\",
      \"severity\": \"${SEV}\",
      \"service\": \"${SVC}\"
    }")

  INCIDENT_ID=$(echo "${CREATE_RESP}" | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])" 2>/dev/null || \
                echo "${CREATE_RESP}" | sed -n 's/.*"id":"\([^"]*\)".*/\1/p')

  # 2. Acknowledge incident on most iterations
  if (( i % 5 != 0 )); then
    curl -fsS -X POST "${BASE_URL}/api/v1/incidents/${INCIDENT_ID}/acknowledge" \
      -H "X-API-Key: ${API_KEY}" > /dev/null
  fi

  # 3. Resolve incident on 2/3 of iterations to populate MTTR metrics
  if (( i % 3 != 0 )); then
    curl -fsS -X POST "${BASE_URL}/api/v1/incidents/${INCIDENT_ID}/resolve" \
      -H "X-API-Key: ${API_KEY}" > /dev/null
  fi

  # 4. Query list and MTTR summary
  curl -fsS "${BASE_URL}/api/v1/incidents?limit=10" -H "X-API-Key: ${API_KEY}" > /dev/null
  curl -fsS "${BASE_URL}/api/v1/metrics/mttr" -H "X-API-Key: ${API_KEY}" > /dev/null
  curl -fsS "${BASE_URL}/api/v1/metrics/summary" -H "X-API-Key: ${API_KEY}" > /dev/null

  echo "[load_test] Iteration ${i}/${ITERATIONS} complete (incident=${INCIDENT_ID}, service=${SVC}, severity=${SEV})"
done

echo "[load_test] Done. Final SLA summary:"
curl -fsS "${BASE_URL}/api/v1/metrics/summary" -H "X-API-Key: ${API_KEY}"
echo ""
