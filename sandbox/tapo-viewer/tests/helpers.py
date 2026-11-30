import io
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FRAME = b"\xff\xd8fakejpeg\xff\xd9"


class FakeStdout:
    def __init__(self, chunks=None, endless=False):
        self.chunks = list(chunks or [])
        self.endless = endless
        self._stop = threading.Event()

    def read1(self, n):
        if self.endless:
            if self._stop.wait(0.01):
                return b""
            return FRAME
        return self.chunks.pop(0) if self.chunks else b""

    def stop(self):
        self._stop.set()


class FakeProc:
    def __init__(self, chunks=None, stderr=b"", endless=False):
        self.stdout = FakeStdout(chunks, endless)
        self.stderr = io.BytesIO(stderr)
        self.returncode = None
        self.terminated = threading.Event()
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15
        self.stdout.stop()
        self.terminated.set()

    def kill(self):
        self.returncode = -9
        self.killed = True
        self.stdout.stop()
        self.terminated.set()

    def wait(self, timeout=None):
        return self.returncode
