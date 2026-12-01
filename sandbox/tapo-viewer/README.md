# Tapo viewer (sandbox)

Local web app: live video of a Tapo IP camera plus pan/tilt buttons. Sandbox trial, not part of the Heimdall spec.
Python 3.12, standard library only, plus the `ffmpeg` binary. Listens on **127.0.0.1 only** (no option to change it).

## Setup

1. **Install ffmpeg** and make sure `ffmpeg -version` works in your terminal.
   Windows: `winget install Gyan.FFmpeg` (then open a new terminal). macOS: `brew install ffmpeg`. Linux: `apt install ffmpeg`.
2. **Enable a camera account** in the Tapo app: Camera settings > Advanced settings > Camera Account. Create a user and password
   (this is not your Tapo cloud login). Note the camera IP (Camera settings > About, or your router).
3. **Fill `.env`** in the repository root (gitignored; see `.env.example` here for the three keys):

   ```text
   TAPO_HOST=<camera ip>
   TAPO_USER=<camera account>
   TAPO_PASSWORD=<camera account password>
   ```

   The names `TAPO_CAM_IP`, `TAPO_CAM_USER` and `TAPO_CAM_PASSWORD` are accepted as aliases of `TAPO_HOST`, `TAPO_USER` and `TAPO_PASSWORD`
   (in `.env` or the environment). If both are set, the `TAPO_HOST`-style name wins. The alias password is redacted like `TAPO_PASSWORD`.
   Real environment variables win over `.env`. Use another file with `TAPO_ENV_FILE=<path>` or `--env-file <path>`.

## Run

```text
python sandbox/tapo-viewer/server.py [--port 8080] [--stream stream1|stream2] [--env-file PATH]
```

Open <http://127.0.0.1:8080/>. Arrow keys or buttons move the camera, space stops. Ctrl+C stops the server and ffmpeg.
`stream2` is the low-resolution stream.

## Helper: start, stop, check

```text
python sandbox/tapo-viewer/tools/viewer.py start  [--port 8080] [--scenario real|unreachable|no-ffmpeg] [--timeout 20]
python sandbox/tapo-viewer/tools/viewer.py status [--port 8080]
python sandbox/tapo-viewer/tools/viewer.py stop   [--port 8080] [--grace 8]
```

- `start` reloads PATH from the Windows registry (Machine + User), runs the server detached, records its PID in
  `<temp dir>/heimdall-tapo-viewer-<port>.json` (outside the repo) and waits for `/api/status`. It refuses to start when the
  port is in use by a process it did not start.
- `status` prints `ffmpeg`, `configured`, `camera_reachable`, `ptz`, whether the port answers on `127.0.0.1` only, and the number
  of ffmpeg processes. It never prints host, user, password or command lines.
- `stop` ends only the server recorded by `start` (graceful first, then forced; on Windows `taskkill /T` also ends its ffmpeg
  children), then checks that the port is free. Servers started any other way are never touched.
- `--scenario unreachable`: `TAPO_HOST=127.0.0.1`, dummy credentials, nonexistent env file (the repo `.env` is not read).
  `--scenario no-ffmpeg`: the same, and every PATH entry containing ffmpeg is removed.

## Smoke check: one command

```text
python sandbox/tapo-viewer/tools/smoke.py [--url http://127.0.0.1:8080] [--no-move] [--save-frame PATH] [--log FILE]... [--seconds 6]
```

Run it against a viewer that is already running (for example started with `viewer.py start`). It prints a pass/fail table and, on the
last line, a JSON summary; exit code 0 means no check failed.

- Checks: `/api/status` fields; the page and `/static/people.js`; 415 and 400 on bad `/api/ptz` requests; `/stream.mjpg` yields complete
  JPEG frames (SOI/EOI) with time to first frame (max 5 s) and frame rate (min 1 fps); `stream_state` is `ok` afterwards; each PTZ
  direction followed by its opposite (up/down, down/up, left/right, right/left), then stop, then home (200 or 501); the credential leak check.
- It opens one stream and closes it (the viewer allows 2 at once, and a browser tab may hold one).
- `--no-move` skips all PTZ commands, so the camera does not move.
- It talks only to the viewer (loopback URLs only), never to the camera, and never sends any password. If the viewer reports
  `auth_failed` it stops and does not retry.
- Leak check: loads the configured credentials itself (like the viewer: `.env`, or `--env-file`) and prints only `leaked: true|false`
  for all response bodies plus the server log files given with `--log` (default: the log written by `viewer.py start`, if present).
- `--save-frame PATH` writes the first frame there; a path inside the repository is refused.
- Not covered: the picture seen in a browser, that the camera physically moves the right way, shutdown/ffmpeg cleanup,
  wrong password (never sent), unreachable camera and missing ffmpeg (use `viewer.py start --scenario ...`, then check `/api/status`).

## Test

```text
python -m unittest discover -s sandbox/tapo-viewer/tests
node --test sandbox/tapo-viewer/tests/
```

No camera or ffmpeg needed (subprocess and network calls are mocked). The Node tests (built-in `node:test`, no npm packages; they need Node.js LTS) cover two things:
`tests/people.test.mjs` the counting logic in `static/people.js`, and `tests/index.test.mjs` the page's
status, PTZ and stream-retry script (run against a fake DOM).

## Routes

| Route | Purpose |
|---|---|
| `GET /` | the page |
| `GET /static/people.js` | counting logic of the person detector (the only static file served; any other `/static/*` is 404) |
| `GET /stream.mjpg` | MJPEG stream (503 JSON error if ffmpeg is missing or the camera fails; after an auth failure, 401 `auth_failed` for 60 s without starting ffmpeg) |
| `POST /api/ptz` | `{"direction": "up\|down\|left\|right\|stop\|home"}`; `home` returns 501 if unsupported; needs `Content-Type: application/json` (415), foreign `Origin` gets 403 |
| `GET /api/status` | ffmpeg, camera reachability, PTZ state and `stream_state` (`ok`, `auth_failed`, `unreachable`, `busy`, `unknown`; last stream outcome). No credentials |
| `POST /api/detection` | `{"persons": <int 0..1000>}` from the page; replies `{"snapshot": "scheduled\|pending\|cooldown\|ignored"}` (see Person snapshots); same 415/403 rules as `/api/ptz`, bad value 400 `bad_persons` |

## Notes

- Credentials are redacted in logs and errors. The RTSP URL (with the password) is visible in the local process list while ffmpeg runs; accepted for a local sandbox.
- Tapo cameras allow only a few concurrent RTSP sessions. Each open browser tab starts its own ffmpeg, so keep one tab open.
- PTZ uses ONVIF on port 2020 (ContinuousMove, then Stop after 0.4 s; RelativeMove as a fallback). If auth fails because of clock skew, the camera's time is used for a retry.

## Person detection

The page shows "In view now" and "Peak since page opened" and can draw boxes around people ("Show boxes", on by default; counting continues when off).
Detection runs **in the browser only**, about every 500 ms after the previous run, on the frames of the displayed video; it is paused while the tab is hidden.
Persons need a score of at least 0.5; "now" is the median of the last 5 counts and the peak is the maximum of that smoothed count.
If a library or the model fails to load (30 s limit) or detection fails 3 times in a row, the counter shows "Detection unavailable"; video and PTZ are unaffected.

Libraries (classic scripts from jsDelivr, exact versions, Subresource Integrity sha384 computed from the files fetched from the URLs below):

| File | Version | SRI |
|---|---|---|
| `https://cdn.jsdelivr.net/npm/@tensorflow/tfjs@4.22.0/dist/tf.min.js` | 4.22.0 | `sha384-vE8hbVJ4lezako5rlvE7bY0BVzWlFhZncPlckrqNwcUQpVtgbENTgZ8TBbnPjZre` |
| `https://cdn.jsdelivr.net/npm/@tensorflow-models/coco-ssd@2.2.3/dist/coco-ssd.min.js` | 2.2.3 | `sha384-7qLdgfEQyO9ZQi9ArRHigK+IBto4XPk468jAqc+fnsXaZIcMAhQeLwzggRK7aESl` |

Both were the `latest` jsDelivr tags on 2026-11-30. To update, change the version in the URL and recompute the hash
(`openssl dgst -sha384 -binary FILE | openssl base64 -A`).

Model: `lite_mobilenet_v2`. From the coco-ssd 2.2.3 source its URL is
`https://storage.googleapis.com/tfjs-models/savedmodel/ssdlite_mobilenet_v2/model.json` (weights are shards next to it). **Not yet confirmed in a browser**:
whether redirects or other origins are involved must be checked in DevTools (Network tab) in the manual check T-0008. Model files are loaded by `fetch` inside
the library, so SRI cannot cover them (accepted for the sandbox). The server sends no Content-Security-Policy; if one is added, allow
`script-src https://cdn.jsdelivr.net` and `connect-src` for the confirmed model origin(s).

**Privacy:** frames never leave the browser: no upload, nothing stored in the browser (no localStorage/IndexedDB). When a person is detected,
the page sends only the person count to this local server (`POST /api/detection`); the server then saves its own copy of a frame to disk
(see Person snapshots). Other network requests are only the two scripts and the model files above.

## Person snapshots

The page reports each detection run that finds at least one person (score >= 0.5, raw count, not the smoothed one). The timing logic
is in `snapshots.py` (tests: `tests/test_snapshots.py`):

- the server saves the **current camera frame 1 s after the detection**, then **ignores detections for 5 s** after the picture;
- detections while a picture is pending or during the 5 s are dropped, not queued (so pictures are at least 6 s apart while someone stays in view);
- if no frame newer than 2 s exists when the timer fires (stream closed or stalled), nothing is saved and no cooldown starts.

Files: `sandbox/tapo-viewer/snapshots/person-YYYYMMDD-HHMMSS-mmm.jpg` (local time), the JPEG exactly as streamed. The folder and every
`person-*.jpg` are **gitignored: never commit them** (real camera images).
Detection runs in the browser, so snapshots are taken only while the page is open and its tab visible.

- **Cap:** at most 1000 snapshots are kept (`MAX_FILES` in `snapshots.py`, about 1.7 h of someone in view).
  Once when the server starts and after each save, the oldest `person-*.jpg` files in the folder beyond the cap are deleted;
  no other file is touched, and the picture just saved never is (oldest is by file name, i.e. local time, so after a DST
  fall-back or a clock reset the order can be off). Copy pictures elsewhere to keep them.
- **Retention:** once when the server starts and on each save, `person-*.jpg` files older than 7 days
  (file modification time, `RETENTION_DAYS` in `snapshots.py`) are deleted too, in addition to the cap.
  Only regular `person-*.jpg` files are touched, never the picture just saved; delete errors are logged.
- **Log:** each saved picture logs one line, `snapshot saved: <file name>`, to stderr. Successful `/api/detection` requests (every 500 ms
  while a person is in view) are not written to the access log; failed ones (400, 403, 415) are.
