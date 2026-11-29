# AGENTS.md

Guidance for AI coding agents working in this repository. Read this first, every session.
How we work with agents, plus skills and runbooks: [agentic-factory/README.md](agentic-factory/README.md).

> Sections marked `TODO` are to be filled in as the project takes shape. Keep this file short. Detailed procedures belong in skills, not here.

## Project

Heimdall is a distributed building-surveillance platform: microservices on Kubernetes, with a Digital Twin module (3D building model reconstructed from pictures, live sensor and detection state, web 3D viewer).

- **The specification is [README.md](README.md).** Requirements have IDs (`PLT-*`, `UPD-*`, `SEC-*`, `TWN-*`). Cite them in plans, commits and PRs.
- If a task conflicts with the specification, stop and ask. Do not silently diverge from it.

## Repository layout

```text
services/<name>/      one folder per service (code, Dockerfile, tests)
web/portal/           SPA + 3D viewer
schemas/              API and event schemas — the single source of truth
deploy/helm/          Helm charts; deploy/local/ for the local cluster
docs/adr/             architecture decision records
agentic-factory/      agent guidelines, templates, runbooks
.claude/skills/       reusable agent skills
```

TODO: update once the first services exist.

## Commands

| Task | Command |
|---|---|
| Set up dev environment | TODO |
| Run all tests | TODO |
| Test one service | TODO |
| Lint / format / type check | TODO |
| Build a service image | TODO |
| Start local cluster | TODO |
| Deploy to local cluster | TODO |

## Conventions

- **Languages:** TODO (proposed: Python + FastAPI for API services, TypeScript + Three.js for the portal).
- **Style:** TODO (formatter, linter, naming).
- **Tests:** every change to behaviour comes with tests. TODO: framework and location.
- **Commits / PRs:** TODO (message format, branch naming). Reference requirement IDs.

## Architecture rules (always apply)

- Services talk only through versioned APIs or the message bus. Never read another service's database (`PLT-02`).
- API and event changes must stay backward compatible with the previous release. Consumers ignore unknown fields (`UPD-05`).
- Database migrations use expand → migrate → contract (`UPD-06`).
- Every deployable service needs readiness/liveness probes, graceful `SIGTERM` handling, ≥ 2 replicas and a PodDisruptionBudget (`UPD-02`–`UPD-04`).
- Never commit secrets, credentials, or real customer data (images, tracks, floor plans).
- Significant technology or design choices get an ADR in `docs/adr/`.

## How to work

1. **Clarify:** restate the goal, scope and constraints. List assumptions and questions before starting.
2. **Plan:** for anything beyond a small fix, write a step-by-step plan with validation and acceptance criteria per step. Wait for approval.
3. **Pilot:** apply the change to one small case first (one service, one schema, one sample) and check it.
4. **Expand and validate:** finish the work, run the tests and checks listed above, and report the results honestly, including failures.
5. **Look for a skill first:** if `.claude/skills/` has one for the task, follow it.

## Stop and ask a human when

- a requirement is unclear or contradicts the specification;
- the change would alter a public API, an event schema, or a database schema;
- you want to add a new dependency or infrastructure component;
- an action is hard to reverse (deleting data or resources, force-pushing, rewriting history);
- tests fail twice and the cause is unclear;
- the work is growing beyond the agreed scope.

## Known pitfalls

TODO: add an entry each time an agent makes the same mistake twice, then consider whether a skill should cover it.
