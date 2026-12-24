# 换源：BASE_REGISTRY换基础镜像的来源，PYPI_INDEX换Python包的来源，说明见docs/deployment.md
ARG BASE_REGISTRY=docker.io/library
FROM ${BASE_REGISTRY}/python:3.12-slim
ARG PYPI_INDEX=https://pypi.org/simple
# 网速慢或者时通时断时，pip默认的15秒超时读不完索引页，整次构建就失败了。多等一会儿、多试几次
ENV PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=10 UV_HTTP_TIMEOUT=120 UV_HTTP_RETRIES=8

WORKDIR /app
RUN pip install --no-cache-dir --index-url "$PYPI_INDEX" uv==0.12.6

# 引擎与后端同仓维护。单独构建时加 --build-context mindiff=packages/mindiff
COPY --from=mindiff . /packages/mindiff
COPY pyproject.toml uv.lock ./
# 先装依赖再放代码，改代码时不用重新下载。换了源也按锁文件里的版本和摘要装
RUN if [ "$PYPI_INDEX" = "https://pypi.org/simple" ]; then uv sync --locked --no-dev --no-cache --no-install-project; else \
      uv export --quiet --frozen --no-dev --no-emit-local -o /tmp/deps.txt && uv venv && \
      uv pip install --no-cache --index-url "$PYPI_INDEX" --require-hashes -r /tmp/deps.txt && \
      uv pip install --no-cache --index-url "$PYPI_INDEX" --no-deps -e /packages/mindiff; fi
COPY proofpilot ./proofpilot
RUN uv pip install --no-cache --index-url "$PYPI_INDEX" --no-deps -e . && mkdir /journal /state && chown 1000:1000 /journal /state
USER 1000:1000

EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "proofpilot.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
