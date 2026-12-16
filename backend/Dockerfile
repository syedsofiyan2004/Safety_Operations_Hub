FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OTEL_SDK_DISABLED=true
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY simulator ./simulator
RUN useradd --uid 10001 --create-home soh && mkdir -p /local /data && chown soh:soh /local /data
USER soh
EXPOSE 8000

FROM runtime AS test
USER root
COPY requirements-dev.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements-dev.lock
COPY tests ./tests
COPY pytest.ini ./
USER soh
