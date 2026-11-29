# Testing

Owned by the `test-architect` agent (`.claude/agents/test-architect.md`). It decides what is tested at which level and how each milestone's targets are proven; `senior-tester` builds the tests and tools; `senior-developer` writes unit tests with the code.

| Document | Content | Status |
|---|---|---|
| `strategy.md` | Test levels (unit, integration, SIL), rules, pipeline stages (every commit, merge, nightly), test data and flaky-test policy | to be written by test-architect |
| `sil.md` | Software-in-the-loop design: simulated sensors, cameras, detections and edge gateways around the real services; time control; measurements | to be written by test-architect |
| `plan-<milestone>.md` | Per milestone: target or requirement → level → scenario → measurement → pass criterion → task | one per milestone, current milestone first |

Test levels in one line each:

- **Unit:** one module or service, no network or real stores; runs in seconds.
- **Integration:** one service with its real dependencies in containers, plus producer/consumer contract tests against `schemas/` (`UPD-05`).
- **SIL:** the real services on a local or dedicated test cluster, driven by simulators; proves latency (`TWN-RT-01`), capacity (`TWN-RT-10`), state rebuild (`TWN-RT-09`) and zero-downtime rollouts (`UPD-01`).

To start: "use the test-architect agent to write the test strategy and the plan for the current milestone".
