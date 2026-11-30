---
id: T-0015
title: Git hooks: close gaps in the pre-commit secrets check from the 4763450 review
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

Code-review findings (minor/nit) on 4763450, report .reviews/20261130-200408-pre-push-4763450.html. Follow-up to T-0014.

## Acceptance criteria

- [ ] Multiline quoted .env values (e.g. a PEM key) are parsed up to the closing quote; each line of 6+ characters is checked as a value under the same key; continuation lines are no longer read as junk keys
- [ ] git check-ignore runs against the real path relative to the repo root (cwd=root), so the script works when run from a subdirectory
- [ ] Type-changed entries are scanned (--diff-filter=ACMT); submodules (mode 160000) still skipped; test replaces a symlink with a file containing a secret
- [ ] Staged blobs are read through one git cat-file --batch process (size from its header for the cap), not two processes per file; a 1000-file temp commit is timed and reported
- [ ] Test test_keys_with_dash_dot_and_bom_file is renamed to match what it tests; python -m unittest discover -s .githooks/tests passes
- [ ] User decision (2026-11-30): a per-key allowlist. A .env line carrying the comment '# secrets-check: ignore' (on the same line, after the value, or on the line directly above) excludes that key from the check; SECRETS_CHECK=0 stays as the last-resort override. Tests cover both placements, that the ignored key's value is not checked while other keys still are, and that the comment text is never mistaken for part of the value. AGENTS.md item 7 documents it.

## Notes

Stdlib only. Temp repos only; never read the real .env. Still never print values.

## Result

Changed .githooks/secrets_check.py, .githooks/tests/test_secrets_check.py, AGENTS.md item 7 (not committed). parse_env: multiline quoted values checked per line under the same key, unclosed quote falls back to single line; per-key ignore via '# secrets-check: ignore' (same line after value/closing quote, preceded by whitespace; or line directly above); '#' inside quotes or glued to an unquoted value stays in the value. check-ignore and diff now run with cwd=repo root; --diff-filter=ACMT, 160000 still skipped. One git cat-file --batch process (writer thread, size from header, oversize content drained). Renamed test to test_keys_with_dash_and_dot. Tests: python -m unittest discover -s .githooks/tests -> 71 tests OK. 1000-file temp repo (about 600 bytes each): secrets_check.py 2.35s, via sh pre-commit 2.97s, leak in multiline PEM line detected. Exec bits unchanged (100755), files LF.
Verified by senior-tester: 71 unit tests OK; byte scan of secrets_check.py, test file, pre-commit: 0 NUL/CR/non-ASCII/control. Manual temp-repo checks: multiline PEM mid-line, unclosed quote, <6 chars, per-key ignore (same line, above, not across blank, no carry-over, glued # not ignored), type-change symlink->file blocked, submodule skipped, 900KB/5MB blobs in sync (oversize listed as skipped), run from subdir, 1000 files 2.96s via hook, modes 100755. Minor: marker after a closing quote is accepted without the leading '#'.
