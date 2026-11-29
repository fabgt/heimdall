---
# Copy this file to .claude/skills/<skill-name>/SKILL.md and replace every <placeholder>.
name: <skill-name>            # lowercase-kebab-case, same as the folder name
description: >-
  <What the skill does, in one sentence.> Use when <concrete triggers: the
  requests, files or situations that should load this skill>. Do not use for
  <near-miss cases that belong to another skill>.
---

# <Skill title>

## Purpose

<One or two sentences: what outcome this skill produces and why it exists.>

**Requirements covered:** <IDs from README.md, e.g. PLT-03, UPD-02, or "none">

## Model and token use

See AGENTS.md, "Defaults for every agent".

- **Recommended model:** <Haiku | Sonnet (default) | Opus>, effort <low | medium | high>. Why: <one line>. Fable only on explicit human request.
- **Scripts:** <which steps are done by scripts in `scripts/` (data collection, generation, validation, rendering), so the model only does the judgment steps. "None" needs a reason.>
- **Input limits:** <what the agent must not read or load in full (big files, generated code, logs) and how it gets a summary instead.>

## When to use

- <trigger 1>
- <trigger 2>

**Not for:** <cases that look similar but need a different approach>

## Inputs

What the agent needs before it starts. If any of these is missing, ask for it instead of guessing.

| Input | Example | Required |
|---|---|---|
| <input> | <example value> | yes / no |

## Assumptions to confirm

When unsure, ask; never guess. In headless runs, record the question in the output and take the safe option. Ask the user to approve these before acting:

- <e.g. "Which API version the change targets">
- <e.g. "Whether a data migration is acceptable">

## Steps

1. **<Step name>**: <what to do>.
   - Output: <what this step produces>
   - Check: <how to verify it worked>
2. **<Step name>**: <…>
   - Output: <…>
   - Check: <…>
3. **Pilot**: run on <small sample> first and show the result before continuing.
4. <…>

## Validation

The work is done only when all of these pass:

- [ ] <command, e.g. `pytest services/<name>`>
- [ ] <command, e.g. `helm lint deploy/helm/<name>`>
- [ ] <manual check, e.g. "rolling update completes with no failed requests">

## On failure

| Symptom | Likely cause | Recovery |
|---|---|---|
| <…> | <…> | <retry / rollback / fix / stop and ask> |

## Stop and ask a human when

- <e.g. validation fails twice for an unclear reason>
- <e.g. the change needs to touch something listed as out of scope>
- <e.g. an action is hard to reverse (deleting data, changing a public API)>

## Output

<What the agent hands back: files changed, a summary, test results, open questions.>

## Resources

<Links to helper scripts or reference files in this folder, and to relevant docs. Delete this section if unused.>

## Changelog

- <YYYY-MM-DD>: <what changed and why (e.g. "added step 2 after agents kept skipping X")>
