# syntax=docker/dockerfile:1
FROM python:3.12-slim AS build
WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --upgrade pip build \
 && python -m build --wheel --outdir /dist

FROM python:3.12-slim
LABEL org.opencontainers.image.title="healthcare-analytics-pipeline" \
      org.opencontainers.image.description="Config-driven healthcare analytics pipeline (synthetic data only)" \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HCP_LOG_FORMAT=json
WORKDIR /app
COPY --from=build /dist/*.whl /tmp/
RUN pip install --no-cache-dir /tmp/*.whl && rm /tmp/*.whl \
 && useradd --create-home --uid 10001 pipeline \
 && mkdir -p /app/data /app/artifacts && chown -R pipeline /app
COPY --chown=pipeline config ./config
COPY --chown=pipeline sql ./sql
USER pipeline
VOLUME ["/app/data", "/app/artifacts"]
ENTRYPOINT ["hcpipeline"]
CMD ["run"]
