FROM python:3.12-slim-bookworm
WORKDIR /data/workflow_scheduler
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    WFS_DATA_DIR=/data/workflow_scheduler/data WFS_LOG_DIR=/data/workflow_scheduler/logs \
    ODBCSYSINI=/data/workflow_scheduler/deploy/root-test/odbc \
    ODBCINI=/data/workflow_scheduler/deploy/root-test/odbc/odbc.ini
RUN apt-get update && apt-get install -y --no-install-recommends unixodbc ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-linux-py312.lock requirements.txt requirements-databases.txt ./
RUN python -m pip install --no-cache-dir -r requirements-linux-py312.lock
RUN python -m pip install --no-cache-dir -c requirements-linux-py312.lock -r requirements-databases.txt
COPY app/ app/
COPY scripts/ scripts/
COPY schema/ schema/
COPY examples/ examples/
COPY docs/onboarding/ docs/onboarding/
COPY deploy/root-test/odbc/ deploy/root-test/odbc/
COPY run.py gunicorn.conf.py ./
RUN groupadd --gid 10001 wfs && useradd --uid 10001 --gid 10001 --create-home wfs \
    && install -d -o wfs -g wfs data logs
USER 10001:10001
EXPOSE 8008
CMD ["python", "scripts/serve.py", "--web-host", "0.0.0.0"]
