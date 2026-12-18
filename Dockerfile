# Cloud processing worker (Cloud Run Job or any container host). Secrets come from the host's secret manager.
FROM python:3.13-slim
WORKDIR /app
COPY requirements-worker.txt .
RUN pip install --no-cache-dir -r requirements-worker.txt
COPY cloud_worker.py recording_agent.py local_server.py excel_sync.py PTU_KNOWLEDGE_BASE.txt ./
ENV LOCAL_SRM=false INCOMING_DIR=/tmp/ptu/incoming PROCESSED_DIR=/tmp/ptu/processed ARCHIVE_DIR=/tmp/ptu/archive \
    FAILED_DIR=/tmp/ptu/failed LOG_DIR=/tmp/ptu/logs LEDGER_DB=/tmp/ptu/ledger.db LOCAL_SRM_DB=/tmp/ptu/unused.db
RUN useradd --create-home worker
USER worker
CMD ["python", "cloud_worker.py", "--once"]
