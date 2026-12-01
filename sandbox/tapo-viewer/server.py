"""Sandbox Tapo viewer: local web UI with live MJPEG video and ONVIF pan/tilt.

Binds to 127.0.0.1 only. There is intentionally no option to change that.
"""
from __future__ import annotations

import json
import signal
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import config as cfg
import onvif
import snapshots
import video

BIND_HOST = "127.0.0.1"
BOUNDARY = "frame"
STATIC = Path(__file__).resolve().parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
AUTH_FAIL_TTL = 60.0  # seconds a camera auth failure is remembered (avoids account lockout)
BODY_TIMEOUT = 1.0  # seconds a client may stall while sending a request body
DRAIN_LIMIT = 1024
MAX_STREAMS = 2  # concurrent ffmpeg processes
FETCH_SITE_OK = {"same-origin", "none"}
DIRECTIONS = ("up", "down", "left", "right", "stop", "home")


def tcp_reachable(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class App:
    """Dependencies of the handler; tests replace the injectable parts."""

    def __init__(self, config: cfg.Config, onvif_client=None, stream_factory=None,
                 ffmpeg_check=video.ffmpeg_available, reachable=tcp_reachable, clock=time.monotonic,
                 max_streams=MAX_STREAMS, snapshot_scheduler=None):
        self.config = config
        self.latest_frame = snapshots.LatestFrame()  # fed by every open stream; read by the snapshot timer
        self.snapshots = snapshot_scheduler or snapshots.SnapshotScheduler(self.latest_frame)
        self.onvif = onvif_client or (onvif.OnvifClient(config.host, config.user, config.password)
                                      if config.configured else None)
        self.stream_factory = stream_factory or (
            lambda: video.stream_frames(video.build_command(config.rtsp_url()), config.redact))
        self.ffmpeg_check = ffmpeg_check
        self.reachable = reachable
        self._clock = clock
        self.max_streams = max_streams
        self._streams = threading.BoundedSemaphore(max_streams)
        self._auth_failed: tuple | None = None  # (credentials key, expiry): ONVIF
        self._stream_auth_failed: tuple | None = None  # same shape: RTSP
        self._stream_outcome = "unknown"  # last stream attempt: ok|unreachable|busy|unknown

    def _cred_key(self) -> tuple:
        c = self.config
        return (c.host, c.user, c.password)

    def auth_failure_cached(self) -> bool:
        """True while a recent auth failure is remembered for the current credentials."""
        f = self._auth_failed
        return bool(f and f[0] == self._cred_key() and self._clock() < f[1])

    def note_auth_failure(self) -> None:
        self._auth_failed = (self._cred_key(), self._clock() + AUTH_FAIL_TTL)

    def stream_auth_cached(self) -> bool:
        """True while a recent RTSP or ONVIF auth failure is remembered (same camera account)."""
        f = self._stream_auth_failed
        return bool(f and f[0] == self._cred_key() and self._clock() < f[1]) or self.auth_failure_cached()

    def note_stream(self, outcome: str) -> None:
        """Record the last stream outcome: ok, unreachable, busy or auth_failed."""
        if outcome == "auth_failed":
            self._stream_auth_failed = (self._cred_key(), self._clock() + AUTH_FAIL_TTL)
            return
        if outcome == "ok":
            self._stream_auth_failed = None
        self._stream_outcome = outcome

    def stream_state(self) -> str:
        f = self._stream_auth_failed
        if f and f[0] == self._cred_key() and self._clock() < f[1]:
            return "auth_failed"
        return self._stream_outcome

    def move(self, direction: str) -> None:
        """PTZ command; raises like OnvifClient.move, but never contacts the camera during a cached auth failure."""
        if self.auth_failure_cached():
            raise onvif.OnvifAuthFailed("auth failed (cached)")
        try:
            self.onvif.move(direction)
        except onvif.OnvifAuthFailed:
            self.note_auth_failure()
            raise

    def ptz_state(self) -> str:
        if self.onvif is None:
            return "not_configured"
        if self.auth_failure_cached():
            return "auth_failed"
        try:
            self.onvif.ensure_ready()
            self._auth_failed = None
            return "ok"
        except onvif.OnvifAuthFailed:
            self.note_auth_failure()
            return "auth_failed"
        except onvif.OnvifUnreachable:
            return "unreachable"
        except onvif.OnvifUnsupported:
            return "unsupported"
        except onvif.OnvifError:
            return "unreachable"

    def status(self) -> dict:
        c = self.config
        reachable = bool(c.host) and self.reachable(c.host, 2020)
        if self.onvif is None:
            ptz = "not_configured"
        elif not reachable:
            ptz = "unreachable"
        else:
            ptz = self.ptz_state()
        return {"ffmpeg": bool(self.ffmpeg_check()), "configured": c.configured,
                "camera_reachable": reachable, "ptz": ptz, "stream": c.stream,
                "stream_state": self.stream_state()}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "TapoViewer"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # redacted access log
            sys.stderr.write(app.config.redact("%s - %s\n" % (self.address_string(), fmt % args)))

        def log_request(self, code="-", size="-"):
            # the page reports detections every 500 ms while a person is in view: log only failures
            if self.command == "POST" and self.path.split("?", 1)[0] == "/api/detection" and code == 200:
                return
            super().log_request(code, size)

        def _json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self, n: int) -> bytes:
            """Read up to n body bytes, giving up after BODY_TIMEOUT seconds of silence (raises OSError)."""
            self.connection.settimeout(BODY_TIMEOUT)
            try:
                return self.rfile.read(n)
            finally:
                self.connection.settimeout(None)

        def _drain_body(self) -> None:
            """Read (bounded, time-limited) the unread request body so closing does not RST the client's reply.

            Sets close_connection unless the whole announced body was consumed, so leftover bytes are never
            parsed as the next request on a keep-alive connection.
            """
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self.close_connection = True
                return
            if length == 0:
                return
            try:
                got = len(self._read_body(min(length, DRAIN_LIMIT))) if length > 0 else -1
            except OSError:
                got = -1
            if got != length:
                self.close_connection = True

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").strip()
            name = host if host.endswith("]") else host.rsplit(":", 1)[0]
            return name in LOCAL_HOSTS

        def _site_ok(self) -> bool:
            """Browsers send Sec-Fetch-Site; refuse cross-site pages that embed our camera views. Absent = non-browser."""
            site = self.headers.get("Sec-Fetch-Site")
            return site is None or site.strip().lower() in FETCH_SITE_OK

        def _origin_ok(self) -> bool:
            """No Origin (non-browser client) is fine; otherwise it must be our own origin."""
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            port = self.server.server_address[1]
            return origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "forbidden_host"})
            path = self.path.split("?", 1)[0]
            if path in ("/api/status", "/stream.mjpg") and not self._site_ok():
                return self._json(403, {"error": "forbidden_site"})
            if path in ("/", "/index.html"):
                body = (STATIC / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/static/people.js":
                body = (STATIC / "people.js").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/status":
                self._json(200, app.status())
            elif path == "/stream.mjpg":
                self._stream()
            else:
                self._json(404, {"error": "not_found"})

        def do_POST(self):
            if not self._host_ok():
                self._drain_body()
                self.close_connection = True
                return self._json(403, {"error": "forbidden_host"})
            path = self.path.split("?", 1)[0]
            if path not in ("/api/ptz", "/api/detection"):
                self._drain_body()  # closes the connection if the body was not fully read
                return self._json(404, {"error": "not_found"})
            if not self._origin_ok():
                self._drain_body()
                self.close_connection = True
                return self._json(403, {"error": "forbidden_origin"})
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                self._drain_body()
                self.close_connection = True
                return self._json(415, {"error": "unsupported_media_type"})
            body_read = False
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= 1024:
                    self._drain_body()
                    raise ValueError
                raw = self._read_body(length)
                body_read = len(raw) == length
                if not body_read:
                    raise ValueError
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError
            except (ValueError, OSError):
                if not body_read:
                    self.close_connection = True  # unread or partial body: never parse leftovers as a request
                return self._json(400, {"error": "bad_request"})
            if path == "/api/detection":
                return self._detection(data)
            direction = data.get("direction")
            if direction not in DIRECTIONS:
                return self._json(400, {"error": "unknown_direction"})
            if app.onvif is None:
                return self._json(503, {"error": "not_configured", "missing": app.config.missing()})
            try:
                app.move(direction)
            except onvif.OnvifAuthFailed:
                return self._json(401, {"error": "auth_failed"})
            except onvif.OnvifUnreachable:
                return self._json(502, {"error": "camera_unreachable"})
            except onvif.OnvifUnsupported:
                return self._json(501, {"error": "unsupported"})
            except onvif.OnvifError:
                return self._json(502, {"error": "ptz_error"})
            self._json(200, {"ok": True})

        def _detection(self, data: dict):
            persons = data.get("persons")
            if type(persons) is not int or not 0 <= persons <= 1000:
                return self._json(400, {"error": "bad_persons"})
            self._json(200, {"snapshot": app.snapshots.on_detection(persons)})

        def _stream(self):
            if not app.ffmpeg_check():
                return self._json(503, {"error": "ffmpeg_missing"})
            if not app.config.configured:
                return self._json(503, {"error": "not_configured", "missing": app.config.missing()})
            if app.stream_auth_cached():  # no ffmpeg, no camera login (account lockout)
                return self._json(401, {"error": "auth_failed"})
            if not app._streams.acquire(blocking=False):
                app.note_stream("busy")
                return self._json(503, {"error": "busy"})
            try:
                frames = app.stream_factory()
            except BaseException:
                app._streams.release()
                raise
            try:
                try:
                    first = next(frames)
                except StopIteration:
                    app.note_stream("unreachable")
                    return self._json(503, {"error": "camera_unreachable"})
                except video.StreamError as exc:
                    app.note_stream("auth_failed" if exc.code == "auth_failed" else "unreachable")
                    return self._json(503, {"error": exc.code})
                app.note_stream("ok")
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={BOUNDARY}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                frame = first
                while True:
                    app.latest_frame.put(frame)
                    self.wfile.write(f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\n"
                                     f"Content-Length: {len(frame)}\r\n\r\n".encode())
                    self.wfile.write(frame + b"\r\n")
                    self.wfile.flush()
                    try:
                        frame = next(frames)
                    except (StopIteration, video.StreamError):
                        break
            except OSError:
                pass  # client went away (BrokenPipe, ConnectionReset)
            finally:
                frames.close()  # kills ffmpeg
                app._streams.release()

    return Handler


def make_server(app: App, port: int) -> ThreadingHTTPServer:
    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server((BIND_HOST, port), make_handler(app))


def main(argv: list[str] | None = None) -> int:
    config = cfg.load_config(argv)
    if config.missing():
        print(f"warning: missing {', '.join(config.missing())} (set in .env or environment); "
              "video and PTZ are disabled until configured.", file=sys.stderr)
    if not video.ffmpeg_available():
        print("warning: ffmpeg not found on PATH; video is disabled.", file=sys.stderr)
    try:
        app = App(config)
        server = make_server(app, config.port)
    except OSError as exc:
        print(f"error: cannot listen on {BIND_HOST}:{config.port}: {exc.strerror or exc}", file=sys.stderr)
        return 1

    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop)
    print(f"Tapo viewer on http://{BIND_HOST}:{config.port}/ (Ctrl+C to stop)", file=sys.stderr)
    try:
        # Old pictures go even if nobody is detected; logs its errors, never raises. Inside the try, after the signal
        # handlers: Ctrl+C during a long prune takes the same clean shutdown path (serve_forever then returns at once).
        app.snapshots.prune_now()
        server.serve_forever()
    except KeyboardInterrupt:
        pass  # defensive: the handlers above turn Ctrl+C into stop(), so this is not normally reached
    finally:
        server.server_close()
        app.snapshots.cancel()
        video.kill_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
