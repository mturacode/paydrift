# syntax=docker/dockerfile:1
# PayDrift: read-only subscription drift audits, once or on a schedule.

FROM python:3.12-slim AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 --create-home --home-dir /home/paydrift \
      --shell /usr/sbin/nologin paydrift \
    && mkdir -p /data && chown paydrift /data
COPY --from=build /wheels /tmp/wheels
RUN pip install --no-cache-dir --no-index --find-links /tmp/wheels paydrift \
    && rm -rf /tmp/wheels
COPY examples /opt/paydrift/examples
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/paydrift-entrypoint
USER 10001
WORKDIR /data
ENTRYPOINT ["paydrift-entrypoint"]
CMD ["audit", "--config", "/config/paydrift.yaml"]
