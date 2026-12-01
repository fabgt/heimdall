---
id: T-0023
title: Tapo viewer: snapshot robustness and 7-day retention (aca1225 review)
owner: senior-developer
status: done
priority: P3
from: human
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Follow-up to T-0022 from the pre-push review of the main merge aca1225 (.reviews/20261201-065327-pre-push-aca1225.html): edge cases in sandbox/tapo-viewer/snapshots.py and two user decisions (2026-12-01): delete snapshots older than 7 days; keep the repo-wide person-*.jpg ignore rule with a comment.

## Acceptance criteria

- [ ] Retention: on each save, person-*.jpg files in the snapshot folder older than 7 days (by modification time) are deleted, in addition to the 1000-file cap; the picture just saved is never deleted; only regular person-*.jpg files are touched; delete errors are logged, not raised. Constant RETENTION_DAYS = 7, injectable clock for tests
- [ ] A failed timer start (the timer factory raises) clears the pending state, so later detections can schedule again without a server restart; test
- [ ] cancel() called between on_detection setting the placeholder and storing the timer handle also stops that timer (e.g. a unique token per schedule; the review's stale-handle race is closed too); test
- [ ] RealTimerTests no longer reads _pending after the timer may have fired: it waits on the saved file or an event instead; the test is not timing-dependent
- [ ] Name collisions within one millisecond produce person-...-123-1.jpg, -2.jpg, ... (no -1-1.jpg suffix pile-up); test
- [ ] .gitignore: a comment above person-*.jpg says it is deliberately repo-wide (real camera images must never be committed anywhere)
- [ ] README Person snapshots section and the T-0022 note mention the 7-day retention (the T-0022 note 'nothing deletes old snapshots' is outdated: add a note through tasks.py, never edit task files directly)
- [ ] python -W error -m unittest discover -s sandbox/tapo-viewer/tests passes

## Notes

Sandbox only. Keep snapshots.py stdlib-only and its timing behaviour (1 s delay, 5 s cooldown, 2 s frame age, 1000 cap) unchanged. Write files with the Write tool and scan for NUL/CR afterwards (AGENTS.md Known pitfalls).

## Result

snapshots.py: RETENTION_DAYS=7 retention in _prune (mtime, regular person-*.jpg only, never the new file, errors logged, injectable epoch clock); per-schedule token + handle so a failed timer start clears pending and cancel() during timer creation cancels that timer (stale fires ignored); collision names -1,-2 from the base stem. Tests: RetentionTests plus new scheduler tests; RealTimerTests waits on an event. .gitignore comment, README retention bullet, T-0022 note. Full sandbox suite: 198 tests OK with -W error.
Verified by senior-tester at e9f894b. python -W error -m unittest discover -s sandbox/tapo-viewer/tests: 198 tests OK. test_snapshots alone (30 tests) run 5 more times with -W error: all OK (~0.12 s each). Criteria checked against code and tests: retention (mtime < epoch-7d, regular person-*.jpg via lstat+S_ISREG, keep excluded, unlink errors logged, RETENTION_DAYS=7, injectable epoch; 1000 cap kept) - RetentionTests; failed timer start clears pending (try/except resets token) - test_failed_timer_start_clears_pending; cancel during timer creation cancels that handle, stale fire ignored by token compare - two tests; RealTimerTests waits on a threading.Event from the log line, no _pending read; collisions use base stem (-1,-2,-3) - test; .gitignore comment present; README retention bullet present; T-0022 note added. Constants unchanged (1.0/5.0/2.0/1000); server.py and static/ unchanged since d02262c (git diff --stat). All findings of review aca1225 addressed (minor x3, nits x3, both questions). Not verified: real-camera run. Remark: review nit that -1 sorts before the unsuffixed name is not addressed (only matters for cap ordering within one ms, tests only).
