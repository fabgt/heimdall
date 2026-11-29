# syntax=docker/dockerfile:1
FROM python:3.12-slim AS build
WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 app
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir /wheels/* && rm -rf /wheels

ARG SERVICE_VERSION=0.0.0
ENV SERVICE_VERSION=${SERVICE_VERSION}

USER 10001
EXPOSE 8080
# Exec form so uvicorn is PID 1 and receives SIGTERM directly (UPD-04).
# Graceful timeout (20 s) + preStop sleep (5 s) must stay below terminationGracePeriodSeconds (30 s).
CMD ["uvicorn", "__PACKAGE_NAME__.main:app", "--host", "0.0.0.0", "--port", "8080", "--timeout-graceful-shutdown", "20", "--no-access-log"]
