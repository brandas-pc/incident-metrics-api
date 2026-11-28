# ==============================================================================
# Stage 1: builder — compiles wheels and installs production dependencies in a venv
# ==============================================================================
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Create an isolated virtual environment so we can copy /opt/venv cleanly to runtime
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy project manifest first to leverage Docker layer caching when only code changes
COPY pyproject.toml ./
COPY app ./app

# Install only production dependencies into /opt/venv
RUN pip install --upgrade pip && pip install .

# ==============================================================================
# Stage 2: runtime — minimal image (~145 MB) with non-root user and no build bloat
# ==============================================================================
FROM python:3.12-slim AS runtime

# Prevent .pyc generation and buffer stdout/stderr so container logs appear immediately
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Create an explicit non-root user and group (UID/GID 10001) to mitigate privilege escalation
RUN groupadd --gid 10001 appgroup && \
    useradd --uid 10001 --gid appgroup --shell /sbin/nologin --create-home appuser

# Copy pre-built virtualenv from builder stage and application source files
COPY --from=builder /opt/venv /opt/venv
COPY --chown=appuser:appgroup app ./app
COPY --chown=appuser:appgroup alembic ./alembic
COPY --chown=appuser:appgroup alembic.ini ./alembic.ini
COPY --chown=appuser:appgroup scripts ./scripts

# Switch to non-root user before exposing port or starting the process
USER appuser

EXPOSE 8000

# Native container healthcheck probing the lightweight liveness endpoint via stdlib urllib
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
