import unittest

import helpers
import video

F1, F2 = b"\xff\xd8aaa\xff\xd9", b"\xff\xd8bbb\xff\xd9"


class SplitterTests(unittest.TestCase):
    def test_frames_split_across_chunks(self):
        s = video.FrameSplitter()
        data = F1 + F2
        out = []
        for i in range(0, len(data), 3):
            out += s.feed(data[i:i + 3])
        self.assertEqual(out, [F1, F2])


class BuildCommandTests(unittest.TestCase):
    def test_rtsp_io_timeout_before_input(self):
        cmd = video.build_command("rtsp://u:p@cam.local:554/stream1")
        self.assertIn("-timeout", cmd)
        i = cmd.index("-timeout")
        self.assertEqual(cmd[i + 1], str(video.RTSP_TIMEOUT_US))
        self.assertLessEqual(video.RTSP_TIMEOUT_US, 5_000_000)
        self.assertLess(i, cmd.index("-i"))  # input option: must precede -i
        self.assertEqual(cmd[cmd.index("-i") + 1], "rtsp://u:p@cam.local:554/stream1")


class StreamTests(unittest.TestCase):
    def test_delayed_stderr_401_is_auth_failed(self):
        import time

        class SlowErr:
            def readline(self):
                if getattr(self, "done", False):
                    return b""
                time.sleep(0.3)
                self.done = True
                return b"401 Unauthorized"

        proc = helpers.FakeProc([])
        proc.stderr = SlowErr()
        with self.assertRaises(video.StreamError) as cm:
            list(video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc))
        self.assertEqual(cm.exception.code, "auth_failed")

    def test_yields_frames_and_kills_child_at_end(self):
        proc = helpers.FakeProc([F1 + F2])
        frames = list(video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc))
        self.assertEqual(frames, [F1, F2])
        self.assertTrue(proc.terminated.is_set())

    def test_popen_called_without_shell(self):
        seen = {}

        def popen(cmd, **kw):
            seen.update(kw, cmd=cmd)
            return helpers.FakeProc([F1])
        list(video.stream_frames(["ffmpeg"], popen=popen))
        self.assertIs(seen["shell"], False)
        self.assertIsInstance(seen["cmd"], list)

    def test_close_kills_child(self):
        proc = helpers.FakeProc(endless=True)
        gen = video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc)
        next(gen)
        gen.close()
        self.assertTrue(proc.terminated.is_set())
        self.assertNotIn(proc, video._active)

    def test_ffmpeg_missing(self):
        def popen(*a, **k):
            raise FileNotFoundError
        with self.assertRaises(video.StreamError) as cm:
            next(video.stream_frames(["ffmpeg"], popen=popen))
        self.assertEqual(cm.exception.code, "ffmpeg_missing")

    def test_no_frames_classified_and_redacted(self):
        err = b"[rtsp] method DESCRIBE failed: 401 Unauthorized rtsp://bob:pw@h/stream1\n"
        proc = helpers.FakeProc([], stderr=err)
        gen = video.stream_frames(["ffmpeg"], redact=lambda s: s.replace("bob:pw@", "***@"),
                                  popen=lambda *a, **k: proc)
        with self.assertRaises(video.StreamError) as cm:
            next(gen)
        self.assertEqual(cm.exception.code, "auth_failed")
        self.assertNotIn("bob:pw", str(cm.exception))

    def test_unreachable_classification(self):
        self.assertEqual(video.classify_stderr("Connection timed out"), "camera_unreachable")

    def test_kill_all(self):
        proc = helpers.FakeProc(endless=True)
        gen = video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc)
        next(gen)
        video.kill_all()
        self.assertTrue(proc.terminated.is_set())
        gen.close()


if __name__ == "__main__":
    unittest.main()
