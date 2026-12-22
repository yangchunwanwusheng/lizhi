FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir uv==0.12.6

# 引擎与后端同仓维护。单独构建时加 --build-context mindiff=packages/mindiff
COPY --from=mindiff . /packages/mindiff
COPY pyproject.toml uv.lock* ./
COPY proofpilot ./proofpilot
RUN uv sync --locked --no-dev && mkdir /journal /state && chown 1000:1000 /journal /state
USER 1000:1000

EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "proofpilot.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
