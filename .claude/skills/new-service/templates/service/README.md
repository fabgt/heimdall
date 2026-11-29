# __SERVICE_NAME__

__DESCRIPTION__

**Requirements covered:** TODO (IDs from the root README.md)

## Interfaces

| Kind | Name | Schema |
|---|---|---|
| HTTP API | TODO | `schemas/__SERVICE_NAME__/` |
| Consumes events | TODO | |
| Publishes events | TODO | |

## Data owned

TODO (or "none, stateless").

## Operational endpoints

| Path | Purpose |
|---|---|
| `/healthz` | Liveness: the process is running. |
| `/readyz` | Readiness: 200 only when dependencies are connected and the pod should receive traffic. 503 during startup and shutdown. |
| `/metrics` | Prometheus metrics. |

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Log level (JSON logs on stdout). |
| `SERVICE_VERSION` | `0.0.0` | Set by the image build / Helm chart. |
| `GRACEFUL_SHUTDOWN_SECONDS` | `20` | Time given to in-flight requests after SIGTERM. Set by the Helm chart (`gracefulShutdownSeconds`). |
| `PORT` | `8080` | Listen port. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | OTLP/HTTP endpoint. Tracing is off when unset. |

## Development

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
pytest
uvicorn __PACKAGE_NAME__.main:app --reload --port 8080   # dev; the container runs: python -m __PACKAGE_NAME__
```

Deployment: Helm chart in [`deploy/helm/__SERVICE_NAME__`](../../deploy/helm/__SERVICE_NAME__).
