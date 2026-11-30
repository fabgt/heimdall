# Sandbox: Tapo camera viewer (design note)

Status: agreed (user, 2026-11-30) · Owner: system-architect · Scope: team trial, **not** part of the Heimdall spec (no milestone, requirement IDs, brief, ADR or schema).

## Goal

A local web app, opened in the browser, that shows the live video of a Tapo IP camera on the home network and steers it (up, down, left, right; optional stop/home).

## Decisions (user, fixed)

| Topic | Decision |
|---|---|
| Location | `sandbox/tapo-viewer/`, outside `services/`; no Helm, Kubernetes or Dockerfile |
| Runtime | Python 3.12, **stdlib only**, plus the `ffmpeg` binary on PATH |
| Video | ffmpeg reads RTSP `rtsp://USER:PASS@HOST:554/stream1` (or `stream2`, low-res) and outputs MJPEG; served as `multipart/x-mixed-replace` |
| Pan/tilt | ONVIF PTZ (`http://HOST:2020/onvif/device_service`), WS-Security UsernameToken PasswordDigest, `urllib` + `xml.etree` |
| Front end | One static HTML/JS page served by the same process; no build, no framework |
| Credentials | Repo-root `.env` (`TAPO_HOST`, `TAPO_USER`, `TAPO_PASSWORD`), gitignored |
| Access | **127.0.0.1 only**, hard requirement; no flag to bind to the LAN (user answer) |
| Camera model | Unknown; `home` stays optional and returns 501 when unsupported (user answer) |

## Components

```mermaid
flowchart LR
    B[Browser: index.html] -- GET /stream.mjpg --> S[server.py<br/>ThreadingHTTPServer 127.0.0.1:8080]
    B -- POST /api/ptz, GET /api/status --> S
    S --> V[video.py: ffmpeg child process<br/>stdout JPEG frames]
    V -- RTSP :554 --> C[(Tapo camera)]
    S --> P[onvif.py: SOAP client<br/>GetCapabilities/GetServices, GetProfiles, PTZ]
    P -- HTTP :2020 --> C
    S --> E[config.py: .env loader + redaction]
```

| Module (suggested) | Responsibility |
|---|---|
| `config.py` | Parse `.env` (repo root by default; `TAPO_ENV_FILE` or `--env-file` overrides; real env vars win). CLI: `--port` (default 8080), `--stream stream1\|stream2`. `redact()` that strips `user:pass@` from URLs and the password from any string. |
| `video.py` | Spawn ffmpeg (`-rtsp_transport tcp -i <url> -f mjpeg -q:v 5 -r 10 pipe:1`, no shell), split stdout into JPEG frames (SOI `FFD8` / EOI `FFD9`), stream them as multipart parts. Kill the child on client disconnect, on error and at shutdown. Nice to have: one shared ffmpeg per process, fanned out to all viewers, stopped when the last one leaves. |
| `onvif.py` | Build SOAP envelopes with the WS-Security header; PasswordDigest = Base64(SHA1(nonce + created + password)). Discover the PTZ XAddr and the first media ProfileToken once (cached). Moves: **ContinuousMove + Stop after ~0.3–0.5 s** (recommended; widest support on Tapo C2xx), RelativeMove as a fallback if ContinuousMove fails. Map SOAP faults / HTTP 401 to an "auth failed" error. |
| `server.py` | Routes below; graceful shutdown on Ctrl+C/SIGTERM (stop server, kill ffmpeg). Logs never contain credentials. |
| `static/index.html` | `<img src="/stream.mjpg">`, a 4-direction pad (+ stop, optional home), keyboard arrows, status/error banner fed by `/api/status` and the PTZ responses. |

## HTTP routes

| Route | Response |
|---|---|
| `GET /` | The static page. |
| `GET /stream.mjpg` | `multipart/x-mixed-replace; boundary=frame`, one JPEG per part. 503 + JSON error if ffmpeg is missing or the camera can't be reached. |
| `POST /api/ptz` | Body `{"direction": "up\|down\|left\|right\|stop\|home"}`. 200 `{"ok": true}`; 400 unknown direction; 502 camera unreachable; 401-style JSON `{"error": "auth_failed"}` on auth failure; 501 for `home` if the camera has no home position. Only `Content-Type: application/json` (else 415); an `Origin` header, if present, must be `http://127.0.0.1:<port>` or `http://localhost:<port>` (else 403); no `Origin` (non-browser client) is allowed. |
| `GET /api/status` | `{"ffmpeg": bool, "camera_reachable": bool, "ptz": "ok\|auth_failed\|unreachable\|unsupported", "stream": "stream1"}`. Never includes host credentials. |

Unknown routes: 404. Requests with a non-local `Host` header can be rejected (cheap DNS-rebinding guard, since the server can move a camera).

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Credential leak (logs, error pages, ffmpeg stderr, process list) | Camera account exposed | `redact()` on every log/error path, including ffmpeg stderr; tests for it; `.env.example` placeholders only. The RTSP URL does appear in the local process list (ffmpeg argv): accepted for a local sandbox, noted in the README. |
| Tapo ONVIF quirks (port 2020, digest clock skew, ContinuousMove needs a timed Stop, no home preset on some models) | PTZ fails silently | Stop always sent after a move; RelativeMove fallback; `home` optional (501). Created timestamp in UTC; if auth fails due to skew, use the camera's time from `GetSystemDateAndTime`. |
| Orphan ffmpeg processes | CPU use, camera stream slots exhausted (Tapo allows few concurrent RTSP sessions) | Kill on disconnect and shutdown; shared ffmpeg is nice to have; test with a mocked `Popen`. |
| Server reachable from the LAN | Anyone on the network steers the camera | Bind `127.0.0.1` only, no option to change it (user decision). |
| ffmpeg not installed yet | No video | `/api/status` and the UI say so clearly; PTZ still works. |
| Windows specifics (no SIGTERM delivery, `CTRL_C`) | Unclean shutdown | Handle `KeyboardInterrupt` and SIGTERM where available; `terminate()` then `kill()` after a timeout. |

## Tasks

| ID | Owner | Verifier | Depends | Title |
|---|---|---|---|---|
| T-0001 | senior-developer | senior-tester | none | Build the sandbox Tapo viewer (live MJPEG video + ONVIF pan/tilt) |
| T-0002 | senior-tester | code-reviewer | T-0001 | Manual check of the Tapo viewer against the real camera |

Acceptance criteria are in the task files (`python tools/tasks/tasks.py list`).
