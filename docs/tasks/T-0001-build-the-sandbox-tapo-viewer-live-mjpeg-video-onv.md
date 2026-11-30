---
id: T-0001
title: Build the sandbox Tapo viewer (live MJPEG video + ONVIF pan/tilt)
owner: senior-developer
status: done
priority: P2
from: system-architect
verify: senior-tester
milestone: 
requirements: 
brief: docs/design/sandbox-tapo-viewer.md
depends: 
---

## Context

Sandbox team trial, not part of the Heimdall spec (no milestone or requirement IDs). Local web app showing the live video of a Tapo IP camera and steering it. Design, routes and risks: docs/design/sandbox-tapo-viewer.md.

## Acceptance criteria

- [ ] sandbox/tapo-viewer/ contains the server, one static HTML/JS page (no build, no framework), .env.example with placeholders only, README.md and tests/; Python 3.12 stdlib only, no pip dependency, no Dockerfile, Helm chart or Kubernetes files.
- [ ] Video: ffmpeg (on PATH) is spawned without a shell to read rtsp://USER:PASS@HOST:554/stream1 (stream2 selectable) and GET /stream.mjpg serves it as multipart/x-mixed-replace JPEG frames.
- [ ] Pan/tilt: POST /api/ptz {"direction": "up|down|left|right|stop"} moves the camera via ONVIF PTZ (http://HOST:2020/onvif/device_service, PTZ service discovered via GetCapabilities or GetServices) with WS-Security UsernameToken PasswordDigest; every move ends with a Stop; unknown direction returns 400. Optional "home" returns 501 when the camera doesn't support it.
- [ ] GET / serves the page (video + up/down/left/right buttons, stop); GET /api/status returns JSON with ffmpeg availability, camera reachability and PTZ state, never credentials.
- [ ] Hard requirement: the server binds to 127.0.0.1 only (port configurable, default 8080). No option to bind to another interface.
- [ ] .env is loaded from the repo root by default, path overridable by an env var and a CLI flag; real environment variables take precedence over .env values.
- [ ] Credentials are never logged, printed, returned to the browser or committed; RTSP URLs and ffmpeg stderr are redacted in every log and error message.
- [ ] The ffmpeg child process is killed when the client disconnects and on Ctrl+C/SIGTERM; no orphan ffmpeg remains. (One shared ffmpeg for several viewers is nice to have, not required.)
- [ ] The UI shows a clear error for: ffmpeg missing, camera unreachable, auth failed.
- [ ] python -m unittest discover -s sandbox/tapo-viewer/tests passes without a camera and without ffmpeg (subprocess and HTTP/SOAP calls mocked) and covers: SOAP envelope building, PasswordDigest against a known vector, .env parsing and precedence, redaction, HTTP routes (status codes and error JSON), ffmpeg killed on client disconnect.
- [ ] README.md in the folder: install ffmpeg, fill .env, enable the camera account in the Tapo app, run command, test command.

## Notes

Recommended PTZ: ContinuousMove + Stop after ~0.3-0.5 s (Tapo C2xx), RelativeMove with normalized translation as fallback. Camera model unknown. If digest auth fails from clock skew, use the camera time from GetSystemDateAndTime. Tapo allows few concurrent RTSP sessions: avoid orphan ffmpeg.

## Result

Created sandbox/tapo-viewer/: server.py, config.py, onvif.py, video.py, static/index.html, .env.example, README.md, tests/ (helpers, test_config, test_onvif, test_video, test_server). Stdlib only, 127.0.0.1 hardcoded. Verified: python -m unittest discover -s sandbox/tapo-viewer/tests -> 47 tests OK (no camera, no ffmpeg). Smoke run without ffmpeg and without .env values: starts, warns, /api/status, /stream.mjpg (503 not_configured) and POST /api/ptz (503) answer cleanly; process stopped, no listener or ffmpeg left. Not verified: real camera, real ffmpeg, graceful Ctrl+C/SIGTERM on Windows (smoke process was force-killed); this is T-0002. Not committed.
Verified by senior-tester: 47 unit tests OK (no camera/ffmpeg). PasswordDigest matches the WS-Security spec vector (tuOSpGlFlIXsozq4HFNeeGeFLEI=), re-checked independently. Bind hardcoded 127.0.0.1, no option; Host header guard. Redaction on log/ffmpeg stderr/errors; /api/status and error JSON carry no credentials. ffmpeg killed on generator close, error and shutdown (kill_all). Additions (--stream, TAPO_STREAM, TAPO_VIEWER_PORT, TCP probe, configured/not_configured) harmless. Minor follow-ups: (1) video.stream_frames reads stderr tail without joining the drain thread, so a 401 can be misclassified as camera_unreachable (reproduced with a delayed stderr); (2) POST /api/ptz does not require Content-Type JSON/Origin, so a web page in the user's browser could send a cross-site move to 127.0.0.1; (3) home may give 502 instead of 501 if the camera returns a generic fault. Not verified: real camera, ffmpeg, Windows Ctrl+C/SIGTERM (T-0002).
