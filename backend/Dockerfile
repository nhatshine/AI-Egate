ARG PYTHON_IMAGE=python:3.12.16-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b
FROM ${PYTHON_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/opt/egate/backend:/opt/egate/ai HOME=/tmp DEEPFACE_HOME=/opt/egate/model-home
RUN python -c "import platform; assert platform.python_version() == '3.12.16'" \
    && groupadd --gid 10001 egate && useradd --uid 10001 --gid 10001 --no-create-home egate
WORKDIR /opt/egate/backend
COPY backend/app ./app
COPY ai/kiosk_ai /opt/egate/ai/kiosk_ai
COPY docker/backend/readiness.py /opt/egate/readiness.py
RUN mkdir -p /opt/egate/data /opt/egate/models /opt/egate/model-home /opt/egate/trust
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "/opt/egate/readiness.py"]
CMD ["python", "-m", "app.serve", "--host", "0.0.0.0", "--port", "8000"]

# Independent lightweight target for isolated deployment wiring; no image/AI claims.
FROM base AS stub
COPY docker/backend/stub-linux-cp312.lock /opt/egate/dependencies.lock
RUN --network=none --mount=type=bind,from=wheels,target=/wheels \
    python -m pip install --no-index --find-links=/wheels --require-hashes -r /opt/egate/dependencies.lock \
    && python -m pip check
USER 10001:10001

# Technical Linux candidate only. Native .debs and wheels are external named contexts.
# Both install steps are offline; no model assets, receipts or secrets enter the image.
FROM base AS real
COPY docker/backend/native-debian13-amd64.lock.json /opt/egate/native-dependencies.lock.json
COPY scripts/ops/prepare_native_context.py /opt/egate/prepare_native_context.py
RUN --network=none --mount=type=bind,from=native,target=/native \
    python /opt/egate/prepare_native_context.py \
        --manifest /opt/egate/native-dependencies.lock.json --input /native --check-only \
    && cd /native && sha256sum -c SHA256SUMS \
    && dpkg -i /native/*.deb && apt-get check \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*
COPY docker/backend/runtime-linux-cp312-x86_64.lock /opt/egate/dependencies.lock
RUN --network=none --mount=type=bind,from=wheels,target=/wheels \
    python -m pip install --no-index --find-links=/wheels --require-hashes -r /opt/egate/dependencies.lock \
    && python -m pip check
USER 10001:10001
