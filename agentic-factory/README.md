# Agentic factory

This folder holds everything that makes AI coding agents (Claude Code, GitHub Copilot, Codex, …) work well on Heimdall: guidelines, templates, and the reusable skills and runbooks we build over time.

The goal is **reliable results**, not maximum autonomy. An agent does its best work on a clear, bounded task with a repeatable process. It does poorly with a vague instruction to "do everything".

## Contents

| Path | What it is |
|---|---|
| [`../AGENTS.md`](../AGENTS.md) | Project guidance read by every agent at the start of a session: what Heimdall is, conventions, commands, rules. Keep it short and current. |
| [`../CLAUDE.md`](../CLAUDE.md) | Imports `AGENTS.md` so Claude Code reads the same guidance. Do not add separate rules here. |
| [`templates/SKILL.md`](templates/SKILL.md) | Template for a new skill (a reusable, repeatable procedure). |
| [`runbooks/`](runbooks/) | Runbooks for multi-step jobs that chain several tasks and tools (see [Runbook template](#runbook-template)). |
| `../.claude/skills/<name>/SKILL.md` | Where finished skills live, so agents can find and load them. |
| [`../.claude/agents/`](../.claude/agents/) | Agent definitions (see [Agent index](#agent-index)). |
| [`../.githooks/`](../.githooks/) | Git hooks that run the reviewer after each commit and before each push. |

---

## Guidelines for reliable results

For larger jobs: **plan the work, prepare the tools, test on a small case, then expand only after checking the results.**

### 1. Define the task

- **State the outcome and requirements in plain language.** Say what "done" looks like, not only what to do. Cite requirement IDs from the [specification](../README.md) (e.g. `UPD-03`, `TWN-RT-01`) when they apply.
- **Specify scope**: what is in, what is out, and the constraints (services you may touch, APIs that must not change, performance targets, deadlines).
- **Ask the agent to list unclear assumptions** and to wait for your approval before it acts on consequential decisions: schema or API changes, new dependencies, data migrations, deleting things, anything touching security or personal data.

> Prompt pattern: *"Goal: … In scope: … Out of scope: … Constraints: … Before you start, list any assumptions you are making and any questions. Do not change X without asking."*

### 2. Plan before execution

- **Break the work into small steps.** For each step give its dependencies, inputs, expected outputs, and how it will be checked.
- **Set acceptance criteria per step** so it is clear when the step is complete (a test passes, an endpoint returns X, latency stays under Y).
- **Review and approve the plan** before the agent starts implementing. Correcting a plan costs far less than correcting code.

> Prompt pattern: *"Write a plan first. For each step: inputs, outputs, validation, acceptance criteria. Stop after the plan and wait for my approval."*

### 3. Test and supervise

- **Run on a small sample first.** One service before all of them, one building before every site, ten records before a full migration. Inspect the result, then expand.
- **Use tests and checks to catch errors.** Unit and integration tests, linters, type checks, `helm lint`, a rolling-update smoke test. Add recovery steps for likely failures (retry, rollback, restore from snapshot).
- **Define when to stop and ask a human** instead of pushing through uncertainty. Typical triggers: tests fail twice for unclear reasons, a requirement looks contradictory, the change grows beyond the agreed scope, or an action is hard to reverse.

### 4. Ask, don't guess

- Every agent asks when it is unsure about the goal, scope, a requirement or the safe choice. It asks *before* acting, with one concise question and options.
- Headless agents (hooks, CI) can't ask, so they take the safe option and write the question into their output. Read and answer the "Questions for you" sections of review reports.

### 5. Spend tokens where judgment is needed

- **Scripts do the mechanical work:** collecting data, filtering, formatting, generating files, rendering reports, validating. **Models do the judgment.** When you notice an agent repeating mechanical steps, write a Python script and put it in the skill's `scripts/` folder.
- Rules decide when they can (no model call). Input is filtered and size-capped. Output is compact JSON. Results are cached by commit or input hash.
- **Pick the cheapest model that does the job:** scripts → Haiku → Sonnet (default) → Opus. Use **Fable only rarely, and only when a human asks for it**. The full table with prices is in [AGENTS.md](../AGENTS.md#defaults-for-every-agent).
- Look at the cost shown in review reports. If something is expensive and routine, move more of it into scripts or rules.

### 6. Make good practices reusable

| Configuration | How it helps | Where it lives here |
|---|---|---|
| **Skill / workflow file** | Stores repeatable instructions the agent can reuse across sessions. | `.claude/skills/<name>/SKILL.md` (from [`templates/SKILL.md`](templates/SKILL.md)) |
| **Runbook** | Connects tasks, tools, inputs, outputs and validation steps for a multi-step job. | [`runbooks/`](runbooks/) |
| **Project-specific guidance** | Helps coding agents follow our requirements and conventions. | [`AGENTS.md`](../AGENTS.md) |

**Keep reusable instructions specific and maintained.**

- If an agent makes the same mistake twice, fix the instruction: add a rule to `AGENTS.md` or a step to the skill.
- Delete instructions that are outdated or never used. Stale guidance is worse than none.
- Review changes to these files like code, in a PR.

These files standardize work across tools (Claude Code, GitHub Copilot in VS Code, and others that read `AGENTS.md`). **They do not replace reviewing plans, tests, and important outputs.** A human still approves plans and merges code.

---

## Automatic code review

Reviews run in three steps, cheapest first. All the plumbing is in [`.githooks/review.py`](../.githooks/review.py) (Python stdlib), following the [defaults for every agent](../AGENTS.md#defaults-for-every-agent):

1. **Rules (no model, free).** A commit of at most 40 changed lines is "OK to merge" immediately, but only when *every* file is allowlisted documentation: `.md`/`.rst` under `docs/`, or a service README (`services/<name>/README.md`). Everything else goes to the model. That includes `*.txt` (e.g. `requirements.txt`), `AGENTS.md`/`CLAUDE.md` at any depth, `.github/`, `docs/adr/`, `docs/design/`, `docs/infra/` and `docs/testing/` (they record decisions), and the root `README.md` (the specification).
2. **Triage ([`commit-triage`](../.claude/agents/commit-triage.md), Sonnet, low effort, about 10 s, around $0.10).** Its answer is **"Trivial: OK to merge"** or **"Deeper review recommended"**, with the reason and the exact command for the deep review.
3. **Deep review ([`code-reviewer`](../.claude/agents/code-reviewer.md), Opus, a few minutes).** Covers correctness, security/GDPR, compliance with the specification's requirement IDs, Kubernetes/rollout safety, tests, maintainability and performance. Findings are rated `critical`, `major`, `minor` or `nit`.

Both agents are read-only and return JSON validated by a schema. The script derives the verdict, renders the HTML and records model, cost, duration and tokens in each report's footer. When an agent is unsure, it doesn't guess: it picks the safe option and asks you under **"Questions for you"**.

| When | What happens | Blocking? |
|---|---|---|
| After each local commit (`post-commit`) | Rules, else triage of the new commit, in the background. Result cached per commit. | No. Committing stays instant. |
| Before each push (`pre-push`) | Deep review of all commits not yet on the remote. **Skipped** when every one of them was triaged "OK to merge". The result is cached per range, so retrying a failed push doesn't pay for a second review. | **Yes, on a critical finding.** Fix it, or push anyway with `REVIEW_BLOCK=0`. Major and minor findings never block. Problems with the reviewer itself (no CLI, errors) never block either. |
| On demand | `sh .githooks/review.sh manual <base> <head> [deep\|triage]` | No |

Reports go to `.reviews/` (gitignored, never committed). The latest one is always `.reviews/latest.html`.

**Setup (once per clone):**

```sh
git config core.hooksPath .githooks
```

The hooks need Python 3.9+ and the Claude Code CLI: `claude` on the PATH, the binary bundled with the VS Code extension (found automatically), or `CLAUDE_BIN=<path or command>`. If either is missing, the hooks print a warning and let the commit or push through.

**Options (environment variables):**

| Variable | Effect |
|---|---|
| `SKIP_REVIEW=1` | Skip any review. |
| `FORCE_REVIEW=1` | Ignore the rule and cache shortcuts. |
| `REVIEW_BLOCK=0` | Don't block the push on critical findings (deliberate override). |
| `TRIAGE_MODEL` / `REVIEW_MODEL` | Model overrides (defaults `sonnet` / `opus`). |
| `ALLOW_FABLE=1` | Permit a Fable model. Without it, Fable is replaced by Opus. |
| `REVIEW_TASKS=0` | Don't let the pre-push review close or send back board tasks it verifies (`docs/tasks/`). |
| `REVIEW_DEBUG=1` | Print a traceback when the reviewer itself fails. Hooks always let the commit or push continue. |

To change *what* is checked, edit the agent definitions. To change the rules, diff limits, models or the report layout, edit `review.py`, and run its tests: `python -m unittest discover -s .githooks/tests`.

---

## Agent index

![Heimdall agents: roles, tasks and interactions](agents-map.svg)

The map is generated from [agents-map.json](agents-map.json) by the [agents-map skill](../.claude/skills/agents-map/SKILL.md), which the team-leader agent runs to keep it current. Don't edit the JSON or the SVG by hand: use the skill's commands.

| Agent | Model | Purpose | Writes? |
|---|---|---|---|
| [commit-triage](../.claude/agents/commit-triage.md) | Sonnet | Quick check of each commit: "OK to merge" or "deeper review recommended" (git hook). | No (JSON only) |
| [code-reviewer](../.claude/agents/code-reviewer.md) | Opus | Detailed review before each push (git hook). | No (JSON only) |
| [system-architect](../.claude/agents/system-architect.md) | Opus | Application design sized to the current milestone (`docs/design/milestones.md`): load model, service scaling, APIs and events. Writes briefs in `docs/design/briefs/` that infra-architect answers; edits `schemas/` after approval. No code, no infra files. | Briefs; schemas after approval |
| [senior-developer](../.claude/agents/senior-developer.md) | Sonnet | Implements board tasks (services, portal, fixes) with tests; follows briefs, schemas and architecture rules; hands work to senior-tester for verification. | Yes (code and tests) |
| [senior-tester](../.claude/agents/senior-tester.md) | Sonnet | Builds the tests test-architect plans: contract, integration, e2e, simulator, SIL, load and rollout tests; proves milestone targets; verifies tasks in review; files bugs as developer tasks with a failing test. Never changes product code. | Yes (tests and test tooling) |
| [team-leader](../.claude/agents/team-leader.md) | Sonnet | Coordinates the agent team: regenerates the kanban board (`docs/tasks/BOARD.md`, local `.kanban/board.html`), writes the status summary, reprioritizes and reassigns, flags blocked and stale work, says which agent to run next. Never creates scope or closes tasks. | status.md and task fields |
| [test-architect](../.claude/agents/test-architect.md) | Opus | Rules and plans testing: strategy for unit, integration and SIL tests, SIL environment design, test plan and pass criteria per milestone (`docs/testing/`); turns them into tasks for senior-tester, senior-developer and infra-architect. Doesn't write the tests. | docs/testing; tasks |
| [ci-engineer](../.claude/agents/ci-engineer.md) | Sonnet | CI pipelines (GitHub Actions or Jenkins, per ADR): jobs, stages, caching; wires the gates test-architect defines in `docs/testing/gates.json`; keeps `tools/ci/ci_check.py` green. May trigger and rerun runs; never secrets, settings or job config outside git. | Pipeline files |
| [infra-architect](../.claude/agents/infra-architect.md) | Opus | Infrastructure and deployment design: options, ADRs (`docs/adr/`), plans; implements under `deploy/` after approval. Starts from `tools/infra/inventory.py`. Never touches live clusters. | After approval |

Agents hand work to each other through the task board ([docs/tasks/](../docs/tasks/README.md)). Use an agent by asking for it ("use the infra-architect agent to …") or with `claude --agent <name>`.

---

## Creating a new skill

1. Do the task by hand with an agent at least once, and note what worked and what went wrong.
2. Copy [`templates/SKILL.md`](templates/SKILL.md) to `.claude/skills/<skill-name>/SKILL.md`.
3. Fill in every section. The `description` decides when an agent picks the skill, so write it as "Use when …" with concrete triggers.
4. Put helper scripts or reference files next to `SKILL.md` and link them from it.
5. Test the skill on a small, real case. Fix the instructions until it works without extra prompting.
6. Open a PR and add the skill to the index below.

### Skill index

| Skill | Purpose | Owner |
|---|---|---|
| [agents-map](../.claude/skills/agents-map/SKILL.md) | Keep the agents map (agentic-factory/agents-map.svg) current: sync with `.claude/agents/`, edit roles and hand-offs through validated commands, lint, order, render, preview. Used by the team-leader. | fabgt |
| [new-service](../.claude/skills/new-service/SKILL.md) | Scaffold a Python/FastAPI service + Helm chart that meets `PLT-*` and `UPD-*` from day one. | fabgt |

<!-- Ideas for next skills:
  - event-schema-change: add or evolve an event schema in schemas/ without breaking N-1 consumers (UPD-05)
  - db-migration: write an expand/migrate/contract migration (UPD-06)
  - rolling-update-check: deploy to the local cluster and verify zero downtime during a rollout
-->

---

## Runbook template

A runbook describes a job that spans several steps, tools or sessions. Save runbooks as `runbooks/<job-name>.md`.

```markdown
# Runbook: <job name>

**Goal:** <outcome in one sentence>
**Scope:** in: <…> / out: <…>
**Constraints:** <…>
**Requirements covered:** <IDs from README.md>

| # | Step | Tool / skill | Inputs | Outputs | Validation | On failure |
|---|------|--------------|--------|---------|------------|------------|
| 1 | <…>  | <…>          | <…>    | <…>     | <…>        | <retry / rollback / stop and ask> |

**Pilot run:** <the small case to try first, and what to inspect>
**Stop and ask a human when:** <conditions>
**Done when:** <acceptance criteria for the whole job>
```
