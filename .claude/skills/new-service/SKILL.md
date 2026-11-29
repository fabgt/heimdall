---
name: new-service
description: >-
  Scaffold a new Heimdall backend service (Python/FastAPI code, Dockerfile,
  tests, Helm chart with probes, graceful shutdown, PodDisruptionBudget and
  autoscaling) that meets the platform requirements PLT-* and UPD-* from
  README.md. Use when the user asks to create, add, bootstrap or scaffold a
  service or microservice (e.g. sensor-ingest, map-service, twin-state). Do not
  use for the web portal (web/portal), for batch/GPU jobs such as
  reconstruction-workers, or for changing an existing service.
---

# New service

## Purpose

Create a new service that is deployable on Kubernetes and can be updated without downtime from its first commit, so platform rules are built in rather than added later.

**Requirements covered:** PLT-01, PLT-03, PLT-04, PLT-05, UPD-02, UPD-03, UPD-04, OBS-01 (metrics, JSON logs, traces), SEC-01 (non-root, read-only container; TLS is handled by ingress/mesh).

## Model and token use

- **Recommended model: Sonnet**, medium effort. Escalate to Opus only for a stateful or latency-critical service design, after asking (see *Assumptions*).
- **The script does the mechanical work:** `scaffold.py` generates every file. Don't write or re-type template files yourself, and don't read the templates unless one needs to change. Spend tokens on the service-specific parts (step 5).

## When to use

- "Create the `sensor-registry` service", "add a new microservice for X", "bootstrap `twin-state`".
- Any new long-running HTTP service listed in README.md §3.1, or a new one the user has approved.

**Not for:**
- `web/portal` (static SPA, different build and chart).
- Batch or GPU work (`reconstruction-workers`): that needs Kubernetes Jobs, not a Deployment.
- Modifying an existing service. Use normal development, plus the schema/migration skills when they exist.

## Inputs

Ask for anything missing. Do not invent the service's responsibility.

| Input | Example | Required |
|---|---|---|
| Service name (kebab-case) | `sensor-registry` | yes |
| One-line description | `CRUD for sensors: type, pose, calibration, status` | yes |
| Responsibility and requirement IDs it implements | `TWN-SEN-01..04` | yes |
| APIs it exposes | `REST /v1/sensors` | yes ("none" is a valid answer) |
| Events it consumes / publishes | `consumes sensors.<site>.raw` | yes ("none" is valid) |
| Data it owns | `PostgreSQL: sensors table` | yes ("stateless" is valid) |

## Assumptions to confirm

Before scaffolding, state these and wait for approval:

- **Stack:** Python 3.12 + FastAPI + uvicorn, Helm chart in `deploy/helm/<name>`. This is the *proposed* stack in README.md §3.2. If the service has tight latency targets (e.g. `twin-state`, `realtime-gateway`, see `TWN-RT-01`), ask whether Python is acceptable or whether to write an ADR for Go/Rust first. In that case, stop: this skill's templates are Python-only.
- **Stateless:** the templates assume a stateless service. If the service owns a database or in-memory state (sharding, snapshots), list what extra is needed (migration tooling per `UPD-06`, StatefulSet or external store, state recovery per `TWN-RT-09`) and agree on it first.
- **Name** matches the service table in README.md §3.1, or the user agrees to add it there.

## Steps

1. **Check the target is free.**
   - Check: `services/<name>/` and `deploy/helm/<name>/` do not exist. If either exists, stop and ask.
2. **Dry run the scaffold.**
   - Run: `python .claude/skills/new-service/scripts/scaffold.py <name> --description "<description>" --dry-run`
   - Output: the list of files to create. Show it to the user.
3. **Scaffold.** Run the same command without `--dry-run`.
   - Output: `services/<name>/` (code, Dockerfile, tests, README) and `deploy/helm/<name>/` (Chart, values, Deployment, Service, PDB, HPA).
4. **Pilot: run the generated tests before changing anything.**
   - Run (from `services/<name>`): create a venv, `pip install -e ".[dev]"`, `pytest`.
   - Check: all tests pass. If they fail, the template is broken: fix the template in this skill, not only the generated copy, then re-scaffold.
5. **Fill in the service.**
   - Replace the `TODO`s in `services/<name>/README.md`: requirements, interfaces, data owned.
   - Add settings to `config.py` (env vars only; secrets via `env` in `values.yaml` from Kubernetes Secrets).
   - Connect dependencies in the `lifespan` startup in `main.py`. Set `health.ready = True` **only after** they work. Drain and close them in the shutdown part.
   - Add API routers under a versioned prefix (`/v1`). Add tests for each endpoint.
6. **Schemas.** If the service exposes an API or publishes/consumes events, add or reference the schemas in `schemas/<name>/` (`PLT-02`, `UPD-05`). Ask before changing a schema owned by another service.
7. **Wire into the repository.**
   - If an umbrella chart exists (`deploy/helm/heimdall/`), add the new chart as a dependency. If not, mention it in the report.
   - Deployment is GitOps with **Argo CD**, which renders charts with `helm template`. Never use `lookup` or other cluster-dependent template logic.
   - If CI exists, add the service to its build/test matrix. If not, mention it in the report.
   - Update the layout and commands in `AGENTS.md` if they changed. Add the service to README.md §3.1 if it is new.
8. **Validate** (see below) and report.

## Validation

The work is done only when all of these pass. Run every command that the local tools allow. For any you cannot run, say so explicitly in the report. Never claim it passed.

- [ ] `pytest` passes in `services/<name>`.
- [ ] If you changed `scaffold.py` or the templates: `python -m unittest discover -s .claude/skills/new-service/tests` passes.
- [ ] `helm lint deploy/helm/<name>` passes.
- [ ] `helm template t deploy/helm/<name>` renders (this is what Argo CD does: no `lookup`, no cluster access) and the output passes an offline schema check such as `kubeconform`.
- [ ] `docker build -t heimdall/<name>:dev services/<name>` succeeds, and the container answers `GET /readyz` with 200.
- [ ] Rendered manifests still contain: `maxUnavailable: 0`, `minReplicas`/`replicas` ≥ 2, readiness + liveness + startup probes, `preStop`, a PodDisruptionBudget, `runAsNonRoot: true`.
- [ ] `preStopSleepSeconds` + `gracefulShutdownSeconds` + `shutdownMarginSeconds` ≤ `terminationGracePeriodSeconds`, and replicas ≥ 2. The chart `fail`s at render time otherwise, so `helm lint` catches it.
- [ ] With `autoscaling.enabled`, the rendered Deployment has **no** `replicas` field (the HPA owns it).
- [ ] No secrets or real customer data in the new files.
- [ ] (When a local cluster exists) a rolling update of the service completes with no failed requests.

## On failure

| Symptom | Likely cause | Recovery |
|---|---|---|
| `scaffold.py` refuses: "already exists" | Name taken or previous partial run | Stop and ask. Never delete existing folders on your own. |
| `ModuleNotFoundError: <package>` in tests | Package not installed in the venv | `pip install -e ".[dev]"` from `services/<name>` |
| Pods restart in a loop | Liveness probe fails, or startup is too slow | Check logs. Keep `/healthz` trivial. Raise `startupProbe.failureThreshold`, not liveness timeouts. |
| `helm lint` fails with `UPD-02`/`UPD-04` | Replicas below 2, or shutdown timings don't add up | Fix the values; the guards in `deployment.yaml` are intentional. |
| Pods never ready | `/readyz` 503 because a dependency is unreachable | Check config and Secrets. Don't fake readiness. |
| Errors (502/connection reset) during rollout | Shutdown order wrong | Check the `preStop` sleep and graceful timeout, and that the container runs `python -m <package>` as PID 1 (exec-form `CMD`). |
| `helm lint` template name collision in umbrella chart | Helper not prefixed with the chart name | Keep the `<name>.` prefix in `_helpers.tpl`. |

### Switching an existing Deployment to autoscaling

A Deployment created with `autoscaling.enabled: false` has `replicas` set and owned by Argo CD. Simply enabling autoscaling drops the field, and the count falls back to 1 on the next sync. Do it in two syncs:

1. Deploy the HPA first, and add `ignoreDifferences` for `/spec/replicas` on the Deployment in the Argo CD Application.
2. Then set `autoscaling.enabled: true`, so `replicas` is no longer rendered.

Ask before doing this on a service that has traffic.

## Stop and ask a human when

- the service is stateful, latency-critical, not HTTP, or a batch job (see *Assumptions*);
- the name or responsibility overlaps an existing service;
- the service would need to read another service's database (`PLT-02`: forbidden; propose an API or event instead);
- a new external dependency or infrastructure component is needed (bus, database, cache): this needs an ADR;
- a validation step fails twice for an unclear reason.

## Output

Report to the user:

- the files created;
- what was filled in beyond the template;
- validation results: each check above as passed / failed / not run (with the reason);
- follow-ups: umbrella chart, CI, schemas, registry, remaining `TODO`s.

## Resources

- [`scripts/scaffold.py`](scripts/scaffold.py) copies the templates and replaces `__SERVICE_NAME__`, `__PACKAGE_NAME__` and `__DESCRIPTION__`, then strips `.tmpl` suffixes. The suffix keeps template Python files out of test discovery and tooling.
- [`templates/service/`](templates/service/) is the Python service template.
- [`templates/chart/`](templates/chart/) is the Helm chart template.
- Platform requirements: [`README.md`](../../../README.md) §2.

When you improve a generated service in a way every service should have, update the template here too.

## Changelog

- 2026-11-29: Created. Python/FastAPI + Helm templates. Python part tested with a pilot scaffold. Helm, Docker and cluster steps not yet tested (no tools installed locally).
