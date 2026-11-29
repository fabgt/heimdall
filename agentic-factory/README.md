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

### 4. Make good practices reusable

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
