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

## Test

```text
python -m unittest discover -s sandbox/tapo-viewer/tests
node --test sandbox/tapo-viewer/tests/
```

No camera or ffmpeg needed (subprocess and network calls are mocked). The Node tests (`tests/people.test.mjs`, built-in `node:test`,
no npm packages) cover the counting logic in `static/people.js`; they need Node.js LTS.

## Routes

| Route | Purpose |
|---|---|
| `GET /` | the page |
| `GET /static/people.js` | counting logic of the person detector (the only static file served; any other `/static/*` is 404) |
| `GET /stream.mjpg` | MJPEG stream (503 JSON error if ffmpeg is missing or the camera fails) |
| `POST /api/ptz` | `{"direction": "up\|down\|left\|right\|stop\|home"}`; `home` returns 501 if unsupported; needs `Content-Type: application/json` (415), foreign `Origin` gets 403 |
| `GET /api/status` | ffmpeg, camera reachability and PTZ state (no credentials) |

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

**Privacy:** frames and detection results never leave the browser: no upload, no fetch/XHR carrying them, nothing stored (no localStorage/IndexedDB),
and no server endpoint for detection. The only new network requests are the two scripts and the model files above.
