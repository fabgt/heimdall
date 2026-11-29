# Task board

How agents hand work to each other. Agents can't call each other, so each task is a file here, and you (or the main session) dispatch them.

- One file per task: `T-NNNN-short-title.md`, with a small header (owner, status, priority, verifier, milestone, requirement IDs, brief, dependencies) and sections for context, acceptance criteria, notes and result.
- The script [tools/tasks/tasks.py](../../tools/tasks/tasks.py) creates, lists and updates tasks, so no model tokens go into bookkeeping. Change the header with `tasks.py set` (status, owner, verifier, priority, milestone, requirements, brief, dependencies) and the body with `new --context/--criteria/--notes` and `tasks.py note`. Agents can't edit task files with the file tools: `.claude/settings.json` denies Edit (and so Write) on `docs/tasks/T-*.md`. Like the `--as human` rule, this is a guardrail, not a sandbox: a shell write (`python -c`, `Set-Content`, `sed -i`) is not blocked. Humans can still edit task files; run `tasks.py check` afterwards.

## Who gives tasks to whom

```mermaid
flowchart LR
    SA[system-architect] -->|platform work| IA[infra-architect]
    SA -->|implementation| DEV[senior-developer]
    SA -->|prove targets| TEST[senior-tester]
    IA -->|chart / config changes| DEV
    DEV -->|review| TEST
    TEST -->|bug + failing test| DEV
    DEV & TEST & IA -->|design gap| SA
```

Typical flow: a design brief is agreed → system-architect splits it into tasks with acceptance criteria → each agent runs its next task → implementation tasks go to `review` → senior-tester verifies → `done`.

## Commands

```sh
python tools/tasks/tasks.py list                        # open tasks
python tools/tasks/tasks.py next senior-developer       # what this agent should do now
python tools/tasks/tasks.py new --from system-architect --owner senior-developer \
    --title "Implement sensor-ingest MQTT endpoint" --priority P1 --milestone M3 \
    --requirements TWN-RT-01 --brief docs/design/briefs/0001-m3-live-state.md --verify senior-tester
python tools/tasks/tasks.py set T-0003 --status review                   # owner: work finished
python tools/tasks/tasks.py set T-0003 --status done --as senior-tester  # only the verifier or a human
python tools/tasks/tasks.py note T-0003 --section result --text "Added X; tests pass"
python tools/tasks/tasks.py check                       # validate all task files
```

To dispatch, say for example: "use the senior-developer agent to run its next task".

## Who closes a task

No agent closes its own work. Every task has a verifier, chosen from the owner unless `--verify` says otherwise:

| Owner | Verifier (default) | How it gets closed |
|---|---|---|
| senior-developer | senior-tester | The tester checks the acceptance criteria, then `set --status done --as senior-tester`, or sends it back to `open`. |
| infra-architect, system-architect, senior-tester | code-reviewer | The pre-push review gets the criteria of every task in `review` that the pushed commits mention (`T-NNNN`). No critical or major finding and criteria met: `done`. Otherwise back to `open`, with the reason in the task's Result. Commit the updated `docs/tasks/` files afterwards. |
| human | human | You. |

A human can always close a task, even without review: `--as human --force`. Agents can't: `.claude/settings.json` denies `--as human` to them (a guardrail, not a sandbox). The rule matches any command text with `tasks.py`, then `--as`, then `human`, so a `git commit -m` message with those words is denied too: rephrase it or use `git commit -F <file>`. A push that mentions a task waiting for code-reviewer always gets the deep review, even if its commits were triaged as trivial (design and docs tasks). Tasks are updated before the remote accepts the push: if the push is rejected, the hook prints the `git checkout -- <files>` command that undoes only its changes. A listed task the reviewer gave no verdict for stays in `review` and is named in the log and the report. `REVIEW_TASKS=0` stops the review from touching tasks.

## Status

`open` → `in-progress` → `review` → `done`. Every task goes through `review`, and only its verifier or a human closes it (`--as human --force` skips review). Changing an existing verifier needs `--force`; a verifier can't be removed. Tasks that depend on a cancelled task stay `open` but never become ready; `check` and `next` warn about them so they get re-planned. Dependency cycles are refused by `set` and reported as errors by `check`. Also `blocked` (waiting on something outside the board), `needs-human` (a decision only you can make) and `cancelled`.

`next` returns, in order: the agent's in-progress task, a task waiting for its verification, then its highest-priority open task whose dependencies are done.

Infra decisions that need a human stay in [../infra/open-questions.md](../infra/open-questions.md); the board is for work.
