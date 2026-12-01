---
id: T-0024
title: Tapo viewer: prune snapshots at startup; prune and test robustness (6069970 review)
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

Follow-up to T-0023 from the pre-push review of 6069970 (.reviews/20261201-071713-pre-push-6069970.html). User decisions (2026-12-01): retention also runs when the server starts (pictures of people must not stay past 7 days just because nobody was detected); a picture written while cancel() runs at shutdown is accepted (no change).

## Acceptance criteria

- [ ] Startup: when the server starts, the snapshot folder is pruned once (7-day retention and 1000 cap) without blocking startup on errors; a missing folder is fine (not created just for pruning); errors are logged, never raised; tests (scheduler-level and that server.main / App triggers it once)
- [ ] Prune robustness: a file that vanishes between glob and lstat (FileNotFoundError or other OSError for that one file) is skipped and the scan continues, so expired and over-cap files are still deleted; an error from the scan itself is still logged; test
- [ ] RealTimerTests: the test joins the timer thread (or waits until pending is cleared) before the temporary folder is removed, so _prune never races the cleanup; repeated runs stay green
- [ ] The Path.unlink failure test uses unittest.mock.patch.object instead of assigning to Path.unlink
- [ ] README Person snapshots: retention also runs at server start
- [ ] python -W error -m unittest discover -s sandbox/tapo-viewer/tests passes

## Notes

Keep timing behaviour (1 s delay, 5 s cooldown, 2 s frame age, 1000 cap, 7 days) and the /api/detection replies unchanged. stdlib only. Write files with the Write/Edit tools and scan for NUL/CR afterwards (AGENTS.md Known pitfalls).
Follow-up from the e88b26a review (main session): startup prune moved inside main()'s try, after the signal handlers, so Ctrl+C during a long prune shuts down cleanly (test added); the six-context-manager with-statement whose backslash continuations were lost is now a parenthesised with ( ... ) block; AGENTS.md pitfall extended to trailing backslashes. viewer.py start timeout not changed: the folder holds about 1000 files, which prune well within its 20 s wait.

## Result

Added SnapshotScheduler.prune_now() (never raises, no folder creation); _prune(keep=None) works without a keep file (cap = max_files then) and skips a file whose lstat fails. server.main() calls app.snapshots.prune_now() once before serve_forever. RealTimerTests joins the timer thread. unlink tests use mock.patch.object. README updated. New tests in test_snapshots (RetentionTests) and test_server (MainStartupPruneTests). 205 tests pass with python -W error; test_snapshots run 6x green.
senior-tester verification of 9cf3a94: all 6 criteria met. (1) prune_now() wraps _prune() in except Exception and logs; probe with an injected epoch that raises ValueError: logged, not raised. Missing folder not created (probe + test). Called once in main() after App/make_server succeed, before serve_forever (MainStartupPruneTests order prune,serve,close,cancel). Startup prune of 20000 files: one pass, cap leaves 1000, 3.9 s on this machine (bounded: single scan, no retries). Only residual raise path is _log itself failing (stderr print), negligible. (2) per-file lstat in own try/except OSError; tests for FileNotFoundError and PermissionError, expired files still deleted; scan-level error still logged. (3) RealTimerTests joins timer thread; test_snapshots 8 extra runs (36 tests) all green. (4) unlink tests use mock.patch.object. (5) README says start and each save. (6) python -W error discover: 205 tests OK. Diff b115ca8..9cf3a94: static/index.html untouched, timing constants unchanged, /api/detection code untouched. Review findings of 6069970 (vanished file, tempdir race, Path.unlink monkeypatch) all addressed. Not verified: real camera, real Windows cleanup race beyond repeats.
