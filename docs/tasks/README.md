# Task board

How agents hand work to each other. Agents can't call each other, so each task is a file here, and you (or the main session) dispatch them.

- One file per task: `T-NNNN-short-title.md`, with a small header (owner, status, priority, verifier, milestone, requirement IDs, brief, dependencies) and sections for context, acceptance criteria, notes and result.
- The script [tools/tasks/tasks.py](../../tools/tasks/tasks.py) creates, lists and updates tasks, so no model tokens go into bookkeeping. Change the header with `tasks.py set` (status, owner, verifier, priority, milestone, requirements, brief, dependencies); edit the body freely. If you edit a header by hand, run `tasks.py check`.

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

A human can always close a task, even without review: `--as human --force`. A push whose commits were all triaged as trivial skips the deep review, so its tasks stay in `review`; the hook prints the manual review command that closes them. `REVIEW_TASKS=0` stops the review from touching tasks.

## Status

`open` → `in-progress` → `review` (when a verifier is set) → `done`. A task with a verifier can't skip `review` unless `--force` is given. Changing or clearing an existing verifier also needs `--force`, and a task in `review` can never lose its verifier. Tasks that depend on a cancelled task stay `open` but never become ready; `check` and `next` warn about them so they get re-planned. Dependency cycles are refused by `set` and reported as errors by `check`. Also `blocked` (waiting on something outside the board), `needs-human` (a decision only you can make) and `cancelled`.

`next` returns, in order: the agent's in-progress task, a task waiting for its verification, then its highest-priority open task whose dependencies are done.

Infra decisions that need a human stay in [../infra/open-questions.md](../infra/open-questions.md); the board is for work.
