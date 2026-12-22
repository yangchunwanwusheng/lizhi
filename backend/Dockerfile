FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir uv==0.12.6

COPY pyproject.toml uv.lock* ./
COPY proofpilot ./proofpilot
RUN uv sync --locked --no-dev && mkdir /journal && chown 1000:1000 /journal
USER 1000:1000

EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "proofpilot.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
