#!/usr/bin/env bash
# ==============================================================================
# Operational Healthcheck Script
# Verifies liveness (/health/live), readiness (/health/ready), and Prometheus
# metrics (/metrics) endpoints. Returns non-zero exit code on any failure.
# ==============================================================================
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"
TIMEOUT="${TIMEOUT:-5}"

echo "[healthcheck] Probing ${BASE_URL} ..."

check_endpoint() {
  local path="$1"
  local expected_status="$2"
  local status_code

  status_code=$(curl -s -o /dev/null -m "${TIMEOUT}" -w "%{http_code}" "${BASE_URL}${path}")
  if [[ "${status_code}" != "${expected_status}" ]]; then
    echo "[ERROR] ${path} returned HTTP ${status_code} (expected ${expected_status})" >&2
    exit 1
  fi
  echo "[OK] ${path} -> HTTP ${status_code}"
}

check_endpoint "/health/live" "200"
check_endpoint "/health/ready" "200"
check_endpoint "/metrics" "200"

echo "[healthcheck] All operational probes passed."
