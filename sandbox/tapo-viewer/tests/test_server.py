import http.client
import json
import threading
import unittest

import helpers
import config
import onvif
import server
import video


class StubOnvif:
    def __init__(self, error=None, ready_error=None):
        self.error, self.ready_error, self.moves = error, ready_error, []

    def move(self, d):
        self.moves.append(d)
        if self.error:
            raise self.error

    def ensure_ready(self):
        if self.ready_error:
            raise self.ready_error


CONFIG = config.Config("cam.local", "bob", "s3cretpw")


class ServerCase(unittest.TestCase):
    def start(self, **kw):
        kw.setdefault("onvif_client", StubOnvif())
        kw.setdefault("ffmpeg_check", lambda: True)
        kw.setdefault("reachable", lambda h, p: True)
        cfg = kw.pop("config", CONFIG)
        self.app = server.App(cfg, **kw)
        self.srv = server.make_server(self.app, 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self._stop)
        self.port = self.srv.server_address[1]

    def _stop(self):
        self.srv.shutdown()
        self.srv.server_close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def ptz(self, direction):
        body = json.dumps({"direction": direction})
        status, data = self.request("POST", "/api/ptz", body, {"Content-Type": "application/json"})
        return status, json.loads(data)


class RouteTests(ServerCase):
    def test_binds_to_loopback_only(self):
        self.start()
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        self.assertEqual(server.BIND_HOST, "127.0.0.1")

    def test_index(self):
        self.start()
        status, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"/stream.mjpg", data)

    def test_404(self):
        self.start()
        self.assertEqual(self.request("GET", "/nope")[0], 404)
        self.assertEqual(self.request("POST", "/nope", "{}")[0], 404)

    def test_foreign_host_header_rejected(self):
        self.start()
        self.assertEqual(self.request("GET", "/api/status", headers={"Host": "evil.example"})[0], 403)

    def test_status_ok_and_no_secrets(self):
        self.start()
        status, data = self.request("GET", "/api/status")
        self.assertEqual(status, 200)
        j = json.loads(data)
        self.assertEqual((j["ffmpeg"], j["camera_reachable"], j["ptz"], j["stream"]),
                         (True, True, "ok", "stream1"))
        for secret in (b"s3cretpw", b"bob", b"cam.local"):
            self.assertNotIn(secret, data)

    def test_status_variants(self):
        self.start(ffmpeg_check=lambda: False, reachable=lambda h, p: False)
        j = json.loads(self.request("GET", "/api/status")[1])
        self.assertEqual((j["ffmpeg"], j["camera_reachable"], j["ptz"]), (False, False, "unreachable"))

    def test_status_auth_failed(self):
        self.start(onvif_client=StubOnvif(ready_error=onvif.OnvifAuthFailed()))
        self.assertEqual(json.loads(self.request("GET", "/api/status")[1])["ptz"], "auth_failed")

    def test_status_not_configured(self):
        self.start(config=config.Config(), onvif_client=None)
        j = json.loads(self.request("GET", "/api/status")[1])
        self.assertEqual((j["configured"], j["ptz"]), (False, "not_configured"))


class PtzTests(ServerCase):
    def test_all_directions(self):
        self.start()
        for d in ("up", "down", "left", "right", "stop"):
            self.assertEqual(self.ptz(d), (200, {"ok": True}))
        self.assertEqual(self.app.onvif.moves, ["up", "down", "left", "right", "stop"])

    def test_unknown_direction_400(self):
        self.start()
        status, j = self.ptz("sideways")
        self.assertEqual((status, j["error"]), (400, "unknown_direction"))
        self.assertEqual(self.app.onvif.moves, [])

    def test_bad_body_400(self):
        self.start()
        js = {"Content-Type": "application/json"}
        self.assertEqual(self.request("POST", "/api/ptz", "not json", js)[0], 400)
        self.assertEqual(self.request("POST", "/api/ptz", "", js)[0], 400)
        self.assertEqual(self.request("POST", "/api/ptz", "[1]", js)[0], 400)

    def test_non_json_content_type_415(self):
        self.start()
        body = json.dumps({"direction": "left"})
        for ctype in ("text/plain", "application/x-www-form-urlencoded", None):
            headers = {"Content-Type": ctype} if ctype else {}
            self.assertEqual(self.request("POST", "/api/ptz", body, headers)[0], 415, ctype)
        self.assertEqual(self.app.onvif.moves, [])

    def test_early_reply_with_body_already_sent_is_readable(self):
        """415/403 are sent without parsing the body; a body that arrives after the reply must not turn the close into an RST."""
        import socket
        import time
        crlf = chr(13) + chr(10)
        self.start()
        body = b"x" * 900
        cases = [(["Content-Type: text/plain"], 415),
                 (["Content-Type: application/json", "Origin: https://evil.example"], 403)]
        for extra, expected in cases:
            lines = ["POST /api/ptz HTTP/1.1", f"Host: 127.0.0.1:{self.port}", *extra,
                     f"Content-Length: {len(body)}", "", ""]
            head = crlf.join(lines).encode()
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
                s.sendall(head)
                time.sleep(0.3)  # the server decides on the headers alone; the body arrives afterwards
                s.sendall(body)
                data = b""
                while (crlf * 2).encode() not in data:
                    chunk = s.recv(4096)
                    self.assertTrue(chunk, "connection closed before a response")
                    data += chunk
            self.assertTrue(data.startswith(f"HTTP/1.1 {expected}".encode()), data[:40])

    def test_json_content_type_with_charset_ok(self):
        self.start()
        h = {"Content-Type": "application/json; charset=utf-8"}
        self.assertEqual(self.request("POST", "/api/ptz", '{"direction": "up"}', h)[0], 200)

    def test_foreign_origin_403(self):
        self.start()
        body = json.dumps({"direction": "left"})
        for origin in ("https://evil.example", "http://127.0.0.1:1", "http://localhost.evil.com", "null"):
            h = {"Content-Type": "application/json", "Origin": origin}
            self.assertEqual(self.request("POST", "/api/ptz", body, h)[0], 403, origin)
        self.assertEqual(self.app.onvif.moves, [])

    def test_same_origin_ok(self):
        self.start()
        body = json.dumps({"direction": "left"})
        for host in ("127.0.0.1", "localhost"):
            h = {"Content-Type": "application/json", "Origin": f"http://{host}:{self.port}"}
            self.assertEqual(self.request("POST", "/api/ptz", body, h)[0], 200, host)

    def test_no_origin_ok(self):
        self.start()
        self.assertEqual(self.ptz("up"), (200, {"ok": True}))

    def test_error_mapping(self):
        cases = [(onvif.OnvifAuthFailed(), 401, "auth_failed"),
                 (onvif.OnvifUnreachable(), 502, "camera_unreachable"),
                 (onvif.OnvifUnsupported(), 501, "unsupported"),
                 (onvif.OnvifError("x"), 502, "ptz_error")]
        for exc, code, name in cases:
            with self.subTest(name):
                self.start(onvif_client=StubOnvif(error=exc))
                status, j = self.ptz("home")
                self.assertEqual((status, j["error"]), (code, name))

    def test_not_configured_503(self):
        self.start(config=config.Config(), onvif_client=None)
        self.assertEqual(self.ptz("up")[0], 503)


class StreamTests(ServerCase):
    def test_ffmpeg_missing_503(self):
        self.start(ffmpeg_check=lambda: False)
        status, data = self.request("GET", "/stream.mjpg")
        self.assertEqual((status, json.loads(data)["error"]), (503, "ffmpeg_missing"))

    def test_camera_error_503(self):
        def factory():
            def gen():
                raise video.StreamError("auth_failed")
                yield
            return gen()
        self.start(stream_factory=factory)
        status, data = self.request("GET", "/stream.mjpg")
        self.assertEqual((status, json.loads(data)["error"]), (503, "auth_failed"))

    def test_multipart_frames(self):
        proc = helpers.FakeProc([helpers.FRAME * 2])
        self.start(stream_factory=lambda: video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/stream.mjpg")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "multipart/x-mixed-replace; boundary=frame")
        body = resp.read()
        conn.close()
        self.assertEqual(body.count(b"--frame"), 2)
        self.assertIn(helpers.FRAME, body)

    def test_ffmpeg_killed_on_client_disconnect(self):
        proc = helpers.FakeProc(endless=True)
        self.start(stream_factory=lambda: video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc))
        import socket
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.sendall(b"GET /stream.mjpg HTTP/1.1\r\nHost: localhost\r\n\r\n")
        self.assertIn(b"200", sock.recv(200))
        sock.close()
        self.assertTrue(proc.terminated.wait(5), "ffmpeg was not terminated after client disconnect")


if __name__ == "__main__":
    unittest.main()
