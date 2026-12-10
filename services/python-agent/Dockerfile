FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY pyproject.toml ./
COPY src ./src

RUN pip install --no-cache-dir ".[worker]" \
    && mkdir -p /app/data /app/eval

EXPOSE 8080

CMD ["python", "-m", "radar_agent.gateway", "--host", "0.0.0.0", "--port", "8080"]
