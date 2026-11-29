# syntax=docker/dockerfile:1
# TODO: pin the base image by digest (python:3.12-slim@sha256:...) and let Renovate/Dependabot bump it.
ARG PYTHON_IMAGE=python:3.12-slim

FROM ${PYTHON_IMAGE} AS build
WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 app
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir /wheels/* && rm -rf /wheels

ARG SERVICE_VERSION=0.0.0
ENV SERVICE_VERSION=${SERVICE_VERSION}

USER 10001
EXPOSE 8080
# Exec form so the server is PID 1 and receives SIGTERM directly (UPD-04).
# The graceful-shutdown timeout comes from GRACEFUL_SHUTDOWN_SECONDS (set by the Helm chart).
CMD ["python", "-m", "__PACKAGE_NAME__"]
