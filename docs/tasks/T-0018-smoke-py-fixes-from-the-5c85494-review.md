---
id: T-0018
title: smoke.py: fixes from the 5c85494 review
owner: senior-tester
status: open
priority: P3
from: human
verify: code-reviewer
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Code review of 5c85494 (report .reviews/20261130-205827-pre-push-5c85494.html): verdict ok, 4 minor, 1 nit, all in smoke.py, which senior-tester owns. User decisions (2026-11-30) on the review's questions: the camera IP is NOT a secret for the leak check (only user and password); the user name is always checked, even if it is a common word (false alarms accepted).

## Acceptance criteria

- [ ] The leak check covers only the user and the password; the camera host is no longer flagged; the user is checked regardless of length
- [ ] Smoke tests no longer depend on real TAPO_* environment variables: they clear or override them so the result is the same on any machine
- [ ] After a PTZ network error, the opposite move is still attempted and no later moves are sent; the run ends with stop
- [ ] A missing or invalid --env-file is a FAIL (or an explicit usage error), never a silent SKIP with exit 0
- [ ] The early-exit JSON summary has the same shape as the normal one, and reports the leak check as not run
- [ ] Unusual inputs (odd status shapes, bad numbers) give a FAIL row, not an uncaught AttributeError/ValueError
- [ ] Tests for each; sandbox suites pass with python -W error; file scan shows no NUL/CR/non-ASCII
- [ ] Added from the main merge review (.reviews/20261130-210710-pre-push-2d08e39.html): smoke.py closes the stream's underlying socket explicitly (response.close() or the raw socket), not only conn.close(), so the slot is freed without waiting for garbage collection; test asserts the server sees the disconnect. README usage line lists --env-file and the tuning flags (--max-first-frame, --min-fps, --log, --save-frame, --no-move).

## Notes

<Constraints, hints, things not to do.>

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
