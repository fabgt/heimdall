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
docs/infra/           infrastructure backlog (open questions for infra-architect)
docs/design/          milestones, scale targets and design briefs (system-architect)
docs/testing/         test strategy, SIL design, test plan per milestone (test-architect)
docs/tasks/           task board: one file per task, handed between agents
tools/infra/          infra inventory and rule checks (stdlib Python, tests in tools/infra/tests/)
tools/design/         load and capacity calculations (system-architect; created on first use)
tools/tasks/          task board script (tasks.py)
agentic-factory/      agent guidelines, templates, runbooks
.claude/skills/       reusable agent skills
```

TODO: update once the first services exist.

## Commands

| Task | Command |
|---|---|
| Set up dev environment | TODO |
| Run all tests | TODO (services). Tooling: `python -m unittest discover -s .githooks/tests`, `-s .claude/skills/new-service/tests`, `-s tools/infra/tests`, `-s tools/tasks/tests`, `-s tools/ci/tests`, `-s .claude/skills/agents-map/tests`, and `-s tools/design/tests` once it exists. Sandbox: `python -m unittest discover -s sandbox/tapo-viewer/tests` and `node --test sandbox/tapo-viewer/tests/` |
| Test one service | TODO |
| Lint / format / type check | TODO |
| Build a service image | TODO |
| Start local cluster | TODO |
| Deploy to local cluster | TODO |
| CI checks: pipeline hygiene and test gates wired at their stage | `python tools/ci/ci_check.py [gates] [--strict]` |
| Live-CI deny rules: check, or regenerate them in `.claude/settings.json` | `python tools/ci/deny_rules.py [--write]` |
| Kanban board: regenerate docs/tasks/BOARD.md and .kanban/board.html | `python tools/tasks/board.py [--check]` |
| Agents map: what needs attention / regenerate (agents-map skill) | `python .claude/skills/agents-map/scripts/agents_map.py status \| render [--check]` |
| Task board: list, next task for an agent, create, update | `python tools/tasks/tasks.py list \| next <agent> \| new ... \| set <id> --status <s>` |
| Infrastructure inventory (charts, Argo CD, ADRs, rule checks) | `python tools/infra/inventory.py [--render] [--strict]` |
| Enable review git hooks (once per clone) | `git config core.hooksPath .githooks` |
| Review a commit range on demand | `sh .githooks/review.sh manual <base> <head> [deep\|triage]` → `.reviews/latest.html` |

## Conventions

- **Languages:** TODO (proposed: Python + FastAPI for API services, TypeScript + Three.js for the portal).
- **Style:** TODO (formatter, linter, naming).
- **Tests:** every change to behaviour comes with tests. TODO: framework and location.
- **Commits / PRs:** TODO (message format, branch naming). Reference requirement IDs, and the task ID (`T-NNNN`) when the commit works on a board task: the pre-push review uses it to verify and close code-reviewer tasks.

## Architecture rules (always apply)

- Services talk only through versioned APIs or the message bus. Never read another service's database (`PLT-02`).
- API and event changes must stay backward compatible with the previous release. Consumers ignore unknown fields (`UPD-05`).
- Database migrations use expand → migrate → contract (`UPD-06`).
- Deployment is GitOps with **Argo CD**, which renders charts with `helm template`. Charts must not depend on the live cluster (no `lookup`). With an HPA, never render `replicas`.
- Every deployable service needs readiness/liveness probes, graceful `SIGTERM` handling, ≥ 2 replicas and a PodDisruptionBudget (`UPD-02`–`UPD-04`).
- Never commit secrets, credentials, or real customer data (images, tracks, floor plans).
- Agents never act on live infrastructure. `.claude/settings.json` denies mutating `kubectl`, `helm`, `argocd` and `terraform` commands (Bash and PowerShell), touching CI secrets, settings or job configuration (gh, jenkins-cli, HTTP clients; generated by `tools/ci/deny_rules.py`, never edited by hand), closing board tasks `--as human`, and editing task files (`docs/tasks/T-*.md`) directly. Changes reach clusters only through git and Argo CD. Don't weaken these rules without a human decision.
- Significant technology or design choices get an ADR in `docs/adr/`.

## Defaults for every agent

These apply to every agent, skill and automation in this repository unless a skill explicitly says otherwise.

### 1. Ask when unsure, never guess

- **Interactive sessions:** if the goal, scope, a requirement or the safe choice is unclear, stop and ask. Ask one concise question with concrete options, recommended option first. Do this before acting, not after.
- **Headless runs** (git hooks, CI, scheduled jobs) can't ask. Instead they:
  - take the safe option (e.g. "needs deep review", "don't change");
  - write the question into their output (`questions` field / "Questions for you" in the report);
  - never present a guess as a fact.
- Small, reversible, conventional choices don't need a question. State the assumption in one line and continue.

### 2. Spend tokens only where judgment is needed

- **Scripts first.** Deterministic work belongs in Python scripts (stdlib, next to the skill or in `.githooks/`/`tools/`), not in the model. That covers collecting git data, parsing, counting, filtering, formatting, rendering reports, scaffolding from templates, and running validations. When an agent repeats the same mechanical steps twice, turn them into a script.
- **Rules before models.** If a rule can decide with certainty, don't call a model. Example: a small docs-only commit is "OK to merge" with no model call.
- **Small, targeted input.** Pre-filter and size-cap what the model sees: exclude lock and generated files, put source before docs, and list what was left out so the model can read it if needed. Read files on demand; don't dump the repository.
- **Compact, structured output.** Headless agents return JSON validated by a schema (`--json-schema`); scripts turn it into HTML or Markdown. Never let a model write boilerplate a script can generate.
- **Least tools, lowest effort that works.** Read-only tools for reviewers. Pass `--effort low` for quick checks. No exploration beyond the task.
- **Cache and reuse.** Key results by commit SHA or input hash and never redo the same work. Example: the pre-push deep review is skipped when every commit was already triaged as trivial.
- **Measure.** Every automated run records model, cost, duration and tokens (shown in each review report's footer). Look at them when something feels expensive.

### 3. Pick the cheapest model that does the job

| Model | Price per 1M tokens (in / out) | Use for |
|---|---|---|
| *none: script or rules* | free | Anything deterministic (see above). Always the first choice. |
| **Haiku** | $0.10 / $0.50 | Mechanical, well-defined tasks: classification, extraction, summarizing logs, validating formats, simple edits. |
| **Sonnet** | $2 / $10 | **Default** for everyday work: features, fixes, tests, docs, triage, skills like `new-service`. |
| **Opus** | $4 / $20 | Deep code reviews, architecture and design, complex multi-service changes, hard debugging, security-sensitive work. |
| **Fable** | $8 / $40 | **Rarely, and only when a human asks for it explicitly:** e.g. a critical design decision, or a problem Opus has already failed on. Never in hooks, CI or other automation. `.githooks/review.py` replaces it with Opus unless `ALLOW_FABLE=1`. |

- Set the model explicitly in every agent definition (`model:` in `.claude/agents/*.md`) and state a recommended model in every skill. Don't rely on the session default.
- Effort is a second lever: `low` for quick checks and subagents, `medium`/`high` for normal work, `xhigh`/`max` only when correctness clearly matters more than cost.
- Escalate one step at a time (Sonnet → Opus), and only when the cheaper model demonstrably fell short.

Prices are the published API rates as of 2026-11. With a subscription the same ratios apply to usage limits.

## How to work

1. **Clarify:** restate the goal, scope and constraints. List assumptions and questions before starting.
2. **Plan:** for anything beyond a small fix, write a step-by-step plan with validation and acceptance criteria per step. Wait for approval.
3. **Pilot:** apply the change to one small case first (one service, one schema, one sample) and check it.
4. **Expand and validate:** finish the work, run the tests and checks listed above, and report the results honestly, including failures.
5. **Look for a skill or agent first:** if `.claude/skills/` has one for the task, follow it. For application design, scaling and milestone targets, use the `system-architect` agent. For infrastructure and deployment design, use the `infra-architect` agent (`.claude/agents/`). They agree through briefs in `docs/design/briefs/`. `test-architect` rules and plans testing (unit, integration, SIL); `senior-developer` implements and `senior-tester` builds the tests and verifies. Work moves between agents as tasks on the board (`docs/tasks/`); `ci-engineer` builds and maintains the CI pipelines and wires the gates test-architect defines; the `team-leader` agent keeps the kanban board (`docs/tasks/BOARD.md`) current and says which agent to run next.
6. **After committing:** each commit is triaged (rules, else `commit-triage` on Sonnet) as "OK to merge" or "deeper review recommended". The `code-reviewer` agent (Opus) reviews before each push, unless all commits were triaged trivial. **A critical finding blocks the push.** Fix it, or override deliberately with `REVIEW_BLOCK=0`. Read `.reviews/latest.html`, answer its questions, and address `major` findings before merging. Never commit `.reviews/`.
7. **Before committing:** the `pre-commit` hook (`.githooks/secrets_check.py`) blocks a commit when staged content contains a value (6+ characters) from the repo-root `.env` or another gitignored `.env*` file. It prints only key names and paths and changes nothing. Files over 1 MiB are listed as skipped. Without Python 3.9+ it prints a notice and lets the commit through. Multiline quoted values (e.g. a PEM key) are checked line by line. To exclude one key (e.g. a non-secret value that is also common text), put `# secrets-check: ignore` after its value on the same line (preceded by whitespace, or after the closing quote) or on the line directly above it; the comment is never part of the value. Last resort for a false positive: commit with `SECRETS_CHECK=0`.

## Stop and ask a human when

- a requirement is unclear or contradicts the specification;
- the change would alter a public API, an event schema, or a database schema;
- you want to add a new dependency or infrastructure component;
- an action is hard to reverse (deleting data or resources, force-pushing, rewriting history);
- tests fail twice and the cause is unclear;
- the work is growing beyond the agreed scope.

## Known pitfalls

Add an entry each time an agent makes the same mistake twice, then consider whether a skill should cover it.

- **Escape sequences in source turn into real characters.** Writing code that contains `\n`, `\r`, `\0` or `\ufeff` through a Bash heredoc, inline `python -c`, or sometimes the Edit tool, can put the real character (even a NUL byte) into the file, which breaks the syntax or quietly changes what a test checks. This happened in T-0014, T-0015, and in the first version of this entry.
  - A backslash at the end of a line (Python line continuation) can be lost the same way: the lines are joined into one long line padded with spaces (T-0024). Avoid continuations: wrap in parentheses instead (for several context managers, `with (` ... `):`, one per line).
  - In tests, prefer forms that hold no backslash: `chr(0xFEFF)`, `bytes([0xEF, 0xBB, 0xBF])`, `"\r\n"` built as `chr(13) + chr(10)`.
  - After writing such a file, scan it for NUL, CR, stray non-ASCII bytes and unexpectedly long lines before running the tests.
