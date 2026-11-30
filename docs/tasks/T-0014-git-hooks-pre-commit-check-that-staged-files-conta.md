---
id: T-0014
title: Git hooks: pre-commit check that staged files contain no .env values
owner: senior-developer
status: done
priority: P2
from: human
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Before the first sandbox commit, the main session checked by hand (inline Python) that no value from the repo-root .env was staged. AGENTS.md: never commit secrets. User approved adding a repo-wide pre-commit hook (2026-11-30). There is no .githooks/pre-commit yet; post-commit and pre-push exist and core.hooksPath points at .githooks.

## Acceptance criteria

- [ ] .githooks/pre-commit (sh, like the existing hooks) calls a stdlib Python check that reads the repo-root .env (and any other .env* files that are gitignored), and searches the staged content (git show :path) of every staged file for each value of 6 characters or more
- [ ] On a hit it blocks the commit and prints only the key name and the file path, never the value; exit code non-zero
- [ ] No .env, or no staged files: exits 0 quickly; binary files are checked as bytes; files larger than a set cap are listed as skipped
- [ ] An explicit override exists for false positives (e.g. SECRETS_CHECK=0) and is documented; the hook never modifies anything
- [ ] Unit tests in .githooks/tests with a temporary git repo and fixture .env; AGENTS.md mentions the hook in the review/commit section; python -m unittest discover -s .githooks/tests passes

## Notes

Stdlib only. Tests must never read the real repo-root .env. Keep it fast (runs on every commit).
Verifier: FAIL on 1 criterion. UTF-8 BOM at start of .env makes the first key be skipped (read_text utf-8 keeps U+FEFF, key.isalnum() false), so its value is not checked. Reproduced in a temp repo (commit passed) and by failing test .githooks/tests/test_secrets_check_bom.py. Fix: read with utf-8-sig. Minor: non-ASCII paths print as replacement chars on the Windows console (block still works); keys with '-' or '.' are skipped; hook fails open if no Python 3.9+. Everything else passed: staged-blob, export/quotes/inline comment/spaces/CRLF, short and empty ignored, rename, delete skipped, spaces in paths, binary, override, 30 files fast.

## Result

Added .githooks/pre-commit (sh wrapper, finds Python 3.9+ like review.sh), .githooks/secrets_check.py (stdlib: parses root .env + gitignored .env*, values >=6 chars, searches staged blobs as bytes via git cat-file, prints only KEY and path, skips files >1 MiB (SECRETS_CHECK_MAX_BYTES) and lists them), .githooks/tests/test_secrets_check.py (13 tests, temp repos, never reads real .env), AGENTS.md item 7. Override: SECRETS_CHECK=0 git commit. Verified: python -m unittest discover -s .githooks/tests -> 51 tests OK; dry run on real empty staged set exit 0 in 0.4s. Not committed. Note: new files are untracked, so the exec bit (other hooks are 100755) must be set on first add: git update-index --chmod=+x .githooks/pre-commit .githooks/secrets_check.py. .gitattributes enforces LF.
Round 2 fixes: parse_env strips a leading BOM and .env is read with utf-8-sig (tester's test_secrets_check_bom.py unchanged, passes); any non-empty key without whitespace accepted (dash, dot); missing-Python behaviour (notice, exit 0) documented in pre-commit header, secrets_check.py docstring and AGENTS.md item 7; stderr reconfigured to utf-8/backslashreplace. Added tests for BOM .env and dash/dot keys. python -m unittest discover -s .githooks/tests: 54 tests OK. Still uncommitted; exec bit must be set on first add (git update-index --chmod=+x .githooks/pre-commit .githooks/secrets_check.py).
Verifier round 2: PASS. 54 tests OK. BOM repro now blocks a real commit end to end; junk lines (no '=', '# KEY=v', blank key, spaced key, short/empty) not loaded; non-ASCII paths print correctly; test files are pure ASCII with escapes intact; fail-open documented.
