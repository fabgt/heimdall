---
id: T-0004
title: Tapo viewer: also accept TAPO_CAM_* key names
owner: senior-developer
status: done
priority: P1
from: human
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

The user's repo-root .env uses TAPO_CAM_IP, TAPO_CAM_USER, TAPO_CAM_PASSWORD. The viewer reads TAPO_HOST, TAPO_USER, TAPO_PASSWORD. User decision (2026-11-30): the viewer accepts both names. Blocks T-0002.

## Acceptance criteria

- [ ] config accepts TAPO_CAM_IP as an alias of TAPO_HOST, TAPO_CAM_USER of TAPO_USER, TAPO_CAM_PASSWORD of TAPO_PASSWORD, from .env and from real environment variables
- [ ] If both a canonical name and its alias are set, the canonical name wins; precedence real env over .env still holds for each name
- [ ] The alias password value is redacted exactly like TAPO_PASSWORD
- [ ] Unit tests cover aliases from .env, from env vars, the canonical-wins rule, and redaction of an alias password; full suite passes
- [ ] README and .env.example mention the alias names

## Notes

Stdlib only. Never read or print the repo-root .env; use temporary fixture files.

## Result

Added ALIASES in sandbox/tapo-viewer/config.py (TAPO_CAM_IP/USER/PASSWORD). Per name: real env (canonical, then alias) beats .env (canonical, then alias). 5 new tests in tests/test_config.py (AliasTests); README and .env.example updated. Suite: 58 tests OK. Not committed.
Verified by senior-tester. Criteria 1-5 met: alias from .env and env (AliasTests), canonical wins in same source, real env beats .env per name (alias in env beats canonical only in .env, accepted), alias password redacted, README and .env.example mention aliases. Suite 58 tests: 18 runs, 16+ OK; 2 runs had 1 error in test_non_json_content_type_415 (pre-existing race on unread request body, unrelated to config; separate task filed).
