FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    API_HOST=0.0.0.0 \
    PORT=7860 \
    RADAR_LOCAL_DB=/app/data/radar_demo.db \
    RADAR_DEMO_MODE=true \
    RADAR_SCHEDULER_ENABLED=false

# Install Python package dependencies (Aliyun mirror speeds up builds on ModelScope Studio)
COPY services/python-agent/pyproject.toml /app/services/python-agent/pyproject.toml
COPY services/python-agent/src /app/services/python-agent/src
RUN pip install --no-cache-dir \
    -i https://mirrors.aliyun.com/pypi/simple/ \
    --extra-index-url https://pypi.org/simple \
    /app/services/python-agent

# Copy runtime configs, L4 evaluation datasets, and single-command launcher
COPY configs /app/configs
COPY eval /app/eval
COPY run_local.py /app/run_local.py

# Ensure writable data/eval directories for non-root container runtimes (ModelScope / HF Spaces)
RUN mkdir -p /app/data /app/eval && chmod -R 777 /app/data /app/eval

EXPOSE 7860

CMD ["python", "run_local.py"]
