---
id: T-0010
title: Tapo viewer: stop repeated logins after an auth failure (lockout risk)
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

Code-review finding (minor) on 9af7fe8, report .reviews/20261130-192921-pre-push-9af7fe8.html: with a wrong password every /api/status poll (10 s per tab) sends two failed ONVIF digest logins (~12/min/tab), and the stream path adds RTSP attempts. This can lock the camera account.

## Acceptance criteria

- [ ] After OnvifAuthFailed, ptz_state returns auth_failed from a cached failure for at least 60 s (or until the config changes) without contacting the camera
- [ ] The clock-skew retry runs only when the camera time offset actually changed, so one wrong password costs at most one extra login
- [ ] After a stream auth failure the page does not retry the stream automatically; the user retries explicitly (button or reload)
- [ ] Unit tests prove: N status polls within the window cause exactly 1 (or 2 with the skew retry) camera login; the cache expires; full suite passes

## Notes

Stdlib only. Never read the repo-root .env. Never test a wrong password against the real camera.

## Result

server.py: App caches OnvifAuthFailed for 60 s (AUTH_FAIL_TTL, keyed on host/user/password, injectable clock); ptz_state and new App.move return auth_failed/401 from the cache without contacting the camera. onvif.py: clock-skew retry only when the camera offset changed by >= 2 s (wrong password with right clock = 1 login, skewed = 2, next attempt 1). index.html: no probe fetch of /stream.mjpg, no auto retry; a Retry stream button appears on error; PTZ handlers scoped to .pad button. Tests: LoginBudgetTests (3, test_onvif), AuthLockoutTests (5) and IndexRetryTests (1) in test_server; all mocks, no camera contact. Full Python suite 78 OK. Not committed.
Verified by senior-tester: LoginBudgetTests/AuthLockoutTests/IndexRetryTests pass (20 polls = 1-2 logins, TTL expiry, config change bypasses cache, success not cached, cached 401 on PTZ without camera contact). Page makes no probe of /stream.mjpg and no auto retry on ptz auth_failed. Cached PTZ 401 is harmless: config is read only at start (restart builds a fresh App) and the cache expires in 60 s. Note: a pure RTSP auth failure with working ONVIF cannot be detected by the page (img gives no code), so it backs off 2-30 s with RTSP logins; no criterion covers it. Suite 97 OK x10.
