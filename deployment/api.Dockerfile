FROM python:3.12-slim AS dependencies
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY services/3-survey_engine_service/requirements.txt ./requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH"
WORKDIR /app
COPY --from=dependencies /opt/venv /opt/venv
RUN useradd --create-home survey && mkdir -p /app/media && chown survey:survey /app /app/media
COPY --chown=survey:survey services/3-survey_engine_service/ ./
USER survey
EXPOSE 8003
# Worker sizing (X-16, measured 2027-01-01; see docs/release-gates.md):
# the submit endpoint is I/O-bound (short transactions, no row locks in the
# hot path), and 2 sync workers capped throughput at ~2/service-time. 8 sync
# workers passed the 20-client gate with p95 552-831 ms on a 20-CPU host in
# every measured phase; 16 workers showed no additional gain at higher
# concurrency (both saturate the same DB + host I/O path), so 8 is kept.
# Revert to "--workers", "2" if a smaller host cannot hold 8 worker
# processes (~65 MiB each when measured).
CMD ["gunicorn", "app.wsgi:application", "--bind", "0.0.0.0:8003", "--workers", "8", "--timeout", "120", "--access-logfile", "-"]
