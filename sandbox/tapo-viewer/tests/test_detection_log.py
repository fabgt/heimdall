import contextlib
import io
import json
import unittest

import helpers  # noqa: F401  (puts the viewer on sys.path)
from test_server import ServerCase


class Scheduler:
    def on_detection(self, persons):
        return "cooldown"

    def cancel(self):
        pass


class DetectionLogTests(ServerCase):
    """The page posts every 500 ms while a person is in view: successful reports must not flood the access log."""

    def logged(self, method, path, body, headers=None):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            status, _ = self.request(method, path, body, {"Content-Type": "application/json", **(headers or {})})
        return status, err.getvalue()

    def test_successful_detection_not_logged(self):
        self.start(snapshot_scheduler=Scheduler())
        for _ in range(3):
            status, log = self.logged("POST", "/api/detection", json.dumps({"persons": 1}))
            self.assertEqual((status, log), (200, ""))

    def test_failed_detection_still_logged(self):
        self.start(snapshot_scheduler=Scheduler())
        status, log = self.logged("POST", "/api/detection", json.dumps({"persons": -1}))
        self.assertEqual(status, 400)
        self.assertIn('"POST /api/detection HTTP/1.1" 400', log)
        status, log = self.logged("POST", "/api/detection?x=1", json.dumps({"persons": 1}),
                                  {"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("403", log)

    def test_other_routes_still_logged(self):
        self.start(snapshot_scheduler=Scheduler())
        status, log = self.logged("POST", "/api/ptz", json.dumps({"direction": "stop"}))
        self.assertEqual(status, 200)
        self.assertIn('"POST /api/ptz HTTP/1.1" 200', log)
        status, log = self.logged("GET", "/api/status", None)
        self.assertIn('"GET /api/status HTTP/1.1" 200', log)


if __name__ == "__main__":
    unittest.main()
