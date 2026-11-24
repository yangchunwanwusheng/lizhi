FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.6 /uv /bin/uv
WORKDIR /service
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
COPY server.py ./
COPY workflows/ ./workflows/
COPY agents/ ./agents/
USER 1000:1000
WORKDIR /tmp
CMD ["/service/.venv/bin/uvicorn", "server:app", "--app-dir", "/service", "--host", "0.0.0.0", "--port", "8091", "--no-access-log"]
