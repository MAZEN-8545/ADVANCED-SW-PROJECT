FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv

# Only the dependencies required by the mock biller servers.
RUN pip install --no-cache-dir \
    fastapi==0.115.6 \
    "uvicorn[standard]==0.34.0" \
    httpx==0.28.1

COPY mock_billers ./mock_billers

# The concrete entrypoint/port is supplied per service in docker-compose.yml.
CMD ["uvicorn", "mock_billers.electroco.main:app", "--host", "0.0.0.0", "--port", "9001", "--workers", "1"]
