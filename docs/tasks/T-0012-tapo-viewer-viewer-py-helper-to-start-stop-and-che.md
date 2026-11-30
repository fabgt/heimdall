---
id: T-0012
title: Tapo viewer: viewer.py helper to start, stop and check the viewer
owner: senior-developer
status: open
priority: P2
from: human
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Agents and the main session started, checked and stopped the viewer by hand 5+ times, and reloaded PATH ~10 times (ffmpeg and Node installed by winget are not on PATH in already-open shells). One tester run gave a wrong result because ffmpeg was not on PATH. AGENTS.md: repeated mechanical steps become scripts.

## Acceptance criteria

- [ ] sandbox/tapo-viewer/tools/viewer.py, stdlib only, with subcommands start, stop, status; --port (default 8080)
- [ ] start reloads PATH from the Windows registry (Machine + User) on Windows before spawning the server, runs it detached, records the PID in a file under the user's temp dir (not in the repo), and waits until /api/status answers or fails with a clear message after a timeout
- [ ] status prints the /api/status fields (ffmpeg, configured, camera_reachable, ptz), whether the port listens on 127.0.0.1 only, and the count of ffmpeg processes; it never prints host, user, password or process command lines
- [ ] stop ends only the server it started (by recorded PID, gracefully first, then forced), then confirms the port is free and reports the ffmpeg count before and after
- [ ] --scenario unreachable runs with TAPO_HOST=127.0.0.1 and dummy credentials and a nonexistent env file; --scenario no-ffmpeg also removes every PATH entry that contains ffmpeg.exe; neither reads the repo-root .env
- [ ] Unit tests (mocked subprocess, sockets, registry) in sandbox/tapo-viewer/tests; README documents the commands; both suites pass

## Notes

Never kill processes it did not start. Don't touch a viewer already running on 8080 unless it was started by this tool.

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
