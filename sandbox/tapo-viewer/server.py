"""Sandbox Tapo viewer: local web UI with live MJPEG video and ONVIF pan/tilt.

Binds to 127.0.0.1 only. There is intentionally no option to change that.
"""
from __future__ import annotations

import json
import signal
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import config as cfg
import onvif
import video

BIND_HOST = "127.0.0.1"
BOUNDARY = "frame"
STATIC = Path(__file__).resolve().parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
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
                 ffmpeg_check=video.ffmpeg_available, reachable=tcp_reachable):
        self.config = config
        self.onvif = onvif_client or (onvif.OnvifClient(config.host, config.user, config.password)
                                      if config.configured else None)
        self.stream_factory = stream_factory or (
            lambda: video.stream_frames(video.build_command(config.rtsp_url()), config.redact))
        self.ffmpeg_check = ffmpeg_check
        self.reachable = reachable

    def ptz_state(self) -> str:
        if self.onvif is None:
            return "not_configured"
        try:
            self.onvif.ensure_ready()
            return "ok"
        except onvif.OnvifAuthFailed:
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
                "camera_reachable": reachable, "ptz": ptz, "stream": c.stream}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "TapoViewer"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # redacted access log
            sys.stderr.write(app.config.redact("%s - %s\n" % (self.address_string(), fmt % args)))

        def _json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _drain_body(self) -> None:
            """Read (bounded) the unread request body so closing does not RST the client's reply."""
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 1024)
                if n > 0:
                    self.rfile.read(n)
            except (ValueError, OSError):
                pass

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").strip()
            name = host if host.endswith("]") else host.rsplit(":", 1)[0]
            return name in LOCAL_HOSTS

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
            if path in ("/", "/index.html"):
                body = (STATIC / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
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
                self.close_connection = True
                self._drain_body()
                return self._json(403, {"error": "forbidden_host"})
            if self.path.split("?", 1)[0] != "/api/ptz":
                self._drain_body()  # keep-alive connection stays in sync
                return self._json(404, {"error": "not_found"})
            if not self._origin_ok():
                self.close_connection = True
                self._drain_body()
                return self._json(403, {"error": "forbidden_origin"})
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                self.close_connection = True
                self._drain_body()
                return self._json(415, {"error": "unsupported_media_type"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= 1024:
                    raise ValueError
                direction = json.loads(self.rfile.read(length)).get("direction")
            except (ValueError, AttributeError):
                return self._json(400, {"error": "bad_request"})
            if direction not in DIRECTIONS:
                return self._json(400, {"error": "unknown_direction"})
            if app.onvif is None:
                return self._json(503, {"error": "not_configured", "missing": app.config.missing()})
            try:
                app.onvif.move(direction)
            except onvif.OnvifAuthFailed:
                return self._json(401, {"error": "auth_failed"})
            except onvif.OnvifUnreachable:
                return self._json(502, {"error": "camera_unreachable"})
            except onvif.OnvifUnsupported:
                return self._json(501, {"error": "unsupported"})
            except onvif.OnvifError:
                return self._json(502, {"error": "ptz_error"})
            self._json(200, {"ok": True})

        def _stream(self):
            if not app.ffmpeg_check():
                return self._json(503, {"error": "ffmpeg_missing"})
            if not app.config.configured:
                return self._json(503, {"error": "not_configured", "missing": app.config.missing()})
            frames = app.stream_factory()
            try:
                try:
                    first = next(frames)
                except StopIteration:
                    return self._json(503, {"error": "camera_unreachable"})
                except video.StreamError as exc:
                    return self._json(503, {"error": exc.code})
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={BOUNDARY}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                frame = first
                while True:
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
        server = make_server(App(config), config.port)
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
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        video.kill_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
