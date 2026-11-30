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
```

No camera or ffmpeg needed (subprocess and network calls are mocked).

## Routes

| Route | Purpose |
|---|---|
| `GET /` | the page |
| `GET /stream.mjpg` | MJPEG stream (503 JSON error if ffmpeg is missing or the camera fails) |
| `POST /api/ptz` | `{"direction": "up\|down\|left\|right\|stop\|home"}`; `home` returns 501 if unsupported; needs `Content-Type: application/json` (415), foreign `Origin` gets 403 |
| `GET /api/status` | ffmpeg, camera reachability and PTZ state (no credentials) |

## Notes

- Credentials are redacted in logs and errors. The RTSP URL (with the password) is visible in the local process list while ffmpeg runs; accepted for a local sandbox.
- Tapo cameras allow only a few concurrent RTSP sessions. Each open browser tab starts its own ffmpeg, so keep one tab open.
- PTZ uses ONVIF on port 2020 (ContinuousMove, then Stop after 0.4 s; RelativeMove as a fallback). If auth fails because of clock skew, the camera's time is used for a retry.
