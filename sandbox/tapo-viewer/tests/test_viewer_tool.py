"""Unit tests for tools/viewer.py. Everything that touches the OS is faked: no process is spawned, killed or looked up,
no real port is probed (the ports used here are only labels), the registry and the repo .env are never read."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import viewer  # noqa: E402


class FakeProc:
    def __init__(self, pid=4242, exit_code=None):
        self.pid, self._exit = pid, exit_code

    def poll(self):
        return self._exit


class FakeDeps:
    def __init__(self, tmpdir, listening=(), alive=(), status=None, ffmpeg=0):
        self._tmp = tmpdir
        self.listening = set(listening)      # ports that accept connections
        self.alive = set(alive)              # pids
        self.status_reply = status
        self.ffmpeg = ffmpeg
        self.ctimes = {}
        self.terminated = []                 # (pid, force)
        self.spawned = []                    # (argv, env, log)
        self.proc = FakeProc()
        self.ignore_graceful = False
        self.others = []
        self.exposed = set()
        self.now = 0.0
        self.environ_value = {"PATH": os.pathsep.join(["C:\\a", "C:\\ffmpeg\\bin"]), "TAPO_HOST": "real.example",
                              "TAPO_CAM_IP": "alias.example", "OTHER": "x"}
        self.registry = ["C:\\reg1"]

    # Deps interface
    def tmpdir(self): return self._tmp
    def environ(self): return dict(self.environ_value)
    def reg_path(self): return list(self.registry)
    def sleep(self, s): self.now += s
    def clock(self): return self.now
    def pid_alive(self, pid): return pid in self.alive
    def create_time(self, pid): return self.ctimes.get(pid)
    def count_ffmpeg(self): return self.ffmpeg
    def other_addresses(self): return self.others

    def can_connect(self, host, port, timeout=1.0):
        if host != viewer.LOOPBACK:
            return (host, port) in self.exposed
        return port in self.listening

    def fetch_status(self, port, timeout=2.0):
        return self.status_reply if port in self.listening else None

    def spawn(self, argv, env, log):
        self.spawned.append((argv, env, log))
        self.alive.add(self.proc.pid)
        return self.proc

    def terminate(self, pid, force):
        self.terminated.append((pid, force))
        if force or not self.ignore_graceful:
            self.alive.discard(pid)
            self.listening.discard(PORT)


PORT = 8099  # a label only; never probed for real
STATUS = {"ffmpeg": True, "configured": True, "camera_reachable": False, "ptz": "unreachable", "stream": "stream1"}


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = self._td.name
        self.lines = []

    def run_cmd(self, d, *argv):
        code = viewer.main(list(argv), d, self.lines.append)
        return code, "\n".join(self.lines)

    def write_state(self, pid=4242, port=PORT, ctime=None):
        viewer.state_path(self.tmp, port).write_text(json.dumps({"pid": pid, "port": port, "ctime": ctime}))


class PathTests(unittest.TestCase):
    def test_merge_adds_registry_entries_without_duplicates(self):
        sep = os.pathsep
        merged = viewer.merge_path(sep.join(["A", "B"]), ["b", "C"] if os.name == "nt" else ["B", "C"])
        self.assertEqual(merged.split(sep), ["A", "B", "C"])

    def test_strip_ffmpeg_removes_only_entries_with_ffmpeg(self):
        sep = os.pathsep
        has = {os.path.join("X", "ffmpeg.exe")}
        out = viewer.strip_ffmpeg(sep.join(["A", "X", "B"]), isfile=lambda p: p in has)
        self.assertEqual(out.split(sep), ["A", "B"])


class StartTests(Base):
    def test_start_spawns_waits_for_status_and_records_pid(self):
        d = FakeDeps(self.tmp, status=STATUS)
        orig = d.spawn
        d.spawn = lambda *a: (orig(*a), d.listening.add(PORT), d.proc)[2]
        code, out = self.run_cmd(d, "start", "--port", str(PORT))
        self.assertEqual(code, 0)
        self.assertIn("started", out)
        st = json.loads(viewer.state_path(self.tmp, PORT).read_text())
        self.assertEqual((st["pid"], st["port"]), (4242, PORT))
        argv, env, log = d.spawned[0]
        self.assertTrue(Path(log).parent == Path(self.tmp))
        self.assertIn(str(PORT), argv)
        self.assertIn("C:\\reg1", env["PATH"])  # registry PATH merged
        self.assertEqual(env["TAPO_HOST"], "real.example")  # real scenario leaves the environment alone

    def test_refuses_port_in_use_by_foreign_process_and_spawns_nothing(self):
        d = FakeDeps(self.tmp, listening={PORT}, status=STATUS)
        code, out = self.run_cmd(d, "start", "--port", str(PORT))
        self.assertEqual(code, 1)
        self.assertIn("did not start", out)
        self.assertEqual(d.spawned, [])
        self.assertEqual(d.terminated, [])
        self.assertFalse(viewer.state_path(self.tmp, PORT).exists())

    def test_foreign_port_refused_even_if_stale_record_exists(self):
        self.write_state(pid=999)  # recorded process is dead
        d = FakeDeps(self.tmp, listening={PORT})
        code, out = self.run_cmd(d, "start", "--port", str(PORT))
        self.assertEqual(code, 1)
        self.assertEqual((d.spawned, d.terminated), ([], []))

    def test_already_running_own_server_is_not_started_twice(self):
        self.write_state()
        d = FakeDeps(self.tmp, listening={PORT}, alive={4242})
        code, out = self.run_cmd(d, "start", "--port", str(PORT))
        self.assertEqual(code, 0)
        self.assertIn("already running", out)
        self.assertEqual(d.spawned, [])

    def test_timeout_gives_clear_message_and_keeps_record(self):
        d = FakeDeps(self.tmp)  # never answers
        code, out = self.run_cmd(d, "start", "--port", str(PORT), "--timeout", "2")
        self.assertEqual(code, 1)
        self.assertIn("no answer", out)
        self.assertTrue(viewer.state_path(self.tmp, PORT).exists())  # so 'stop' can end it

    def test_early_exit_reported_and_record_removed(self):
        d = FakeDeps(self.tmp)
        d.proc = FakeProc(exit_code=3)
        code, out = self.run_cmd(d, "start", "--port", str(PORT))
        self.assertEqual(code, 1)
        self.assertIn("exited", out)
        self.assertFalse(viewer.state_path(self.tmp, PORT).exists())


class ScenarioTests(Base):
    def env(self, scenario):
        return viewer.build_env(scenario, PORT, {"PATH": os.pathsep.join(["A", "F"]), "TAPO_HOST": "real.example",
                                                  "TAPO_USER": "realuser", "TAPO_CAM_IP": "alias", "OTHER": "1"},
                                self.tmp, reg_path=lambda: [], isfile=lambda p: p == os.path.join("F", "ffmpeg.exe"))

    def test_unreachable_uses_dummy_values_and_missing_env_file(self):
        env, args = self.env("unreachable")
        self.assertEqual(env["TAPO_HOST"], "127.0.0.1")
        self.assertEqual(env["TAPO_USER"], "dummy")
        self.assertNotIn("real", env["TAPO_PASSWORD"])
        self.assertNotIn("TAPO_CAM_IP", env)
        self.assertEqual(args[0], "--env-file")
        self.assertFalse(os.path.exists(args[1]))
        self.assertEqual(env["TAPO_ENV_FILE"], args[1])
        self.assertIn("F", env["PATH"].split(os.pathsep))  # ffmpeg kept

    def test_no_ffmpeg_also_strips_ffmpeg_path_entries(self):
        env, args = self.env("no-ffmpeg")
        self.assertEqual(env["PATH"].split(os.pathsep), ["A"])
        self.assertEqual(env["TAPO_HOST"], "127.0.0.1")
        self.assertEqual(args[0], "--env-file")

    def test_real_scenario_does_not_touch_env_file_or_credentials(self):
        env, args = self.env("real")
        self.assertEqual(args, [])
        self.assertEqual(env["TAPO_HOST"], "real.example")

    def test_default_env_file_never_read_by_scenarios(self):
        # build_env must not open any file: make open() explode.
        import builtins
        orig = builtins.open
        builtins.open = lambda *a, **k: (_ for _ in ()).throw(AssertionError("file read"))
        try:
            self.env("unreachable")
            self.env("no-ffmpeg")
        finally:
            builtins.open = orig


class StatusTests(Base):
    def test_prints_fields_loopback_and_ffmpeg_count(self):
        self.write_state()
        d = FakeDeps(self.tmp, listening={PORT}, alive={4242}, status=STATUS, ffmpeg=2)
        d.others = ["192.0.2.5"]
        code, out = self.run_cmd(d, "status", "--port", str(PORT))
        self.assertEqual(code, 0)
        for f in ("ffmpeg: True", "configured: True", "camera_reachable: False", "ptz: unreachable"):
            self.assertIn(f, out)
        self.assertIn("loopback only: yes", out)
        self.assertIn("ffmpeg processes: 2", out)
        self.assertIn("started by this tool", out)

    def test_flags_exposed_listener(self):
        d = FakeDeps(self.tmp, listening={PORT}, status=STATUS)
        d.others = ["192.0.2.5"]
        d.exposed = {("192.0.2.5", PORT)}
        _, out = self.run_cmd(d, "status", "--port", str(PORT))
        self.assertIn("loopback only: NO", out)
        self.assertIn("not started by this tool", out)

    def test_not_listening(self):
        d = FakeDeps(self.tmp)
        _, out = self.run_cmd(d, "status", "--port", str(PORT))
        self.assertIn("not listening", out)
        self.assertIn("owner: none", out)

    def test_never_prints_secrets_or_command_lines(self):
        d = FakeDeps(self.tmp, listening={PORT}, status={**STATUS, "host": "secret-host", "password": "secret-pw"})
        _, out = self.run_cmd(d, "status", "--port", str(PORT))
        for bad in ("secret-host", "secret-pw", "real.example", "python", "server.py", "--port"):
            self.assertNotIn(bad, out)


class StopTests(Base):
    def test_no_record_kills_nothing(self):
        d = FakeDeps(self.tmp, listening={PORT}, alive={1234})
        code, out = self.run_cmd(d, "stop", "--port", str(PORT))
        self.assertEqual(code, 0)
        self.assertEqual(d.terminated, [])
        self.assertIn("never touched", out)

    def test_graceful_stop_of_recorded_pid_only(self):
        self.write_state()
        d = FakeDeps(self.tmp, listening={PORT}, alive={4242, 8080, 5555}, ffmpeg=1)
        code, out = self.run_cmd(d, "stop", "--port", str(PORT))
        self.assertEqual(code, 0)
        self.assertEqual(d.terminated, [(4242, False)])
        self.assertIn("gracefully", out)
        self.assertIn("is free", out)
        self.assertIn("before 1, after 1", out)
        self.assertFalse(viewer.state_path(self.tmp, PORT).exists())
        self.assertEqual(d.alive, {8080, 5555})

    def test_forced_after_grace(self):
        self.write_state()
        d = FakeDeps(self.tmp, listening={PORT}, alive={4242})
        d.ignore_graceful = True
        code, out = self.run_cmd(d, "stop", "--port", str(PORT), "--grace", "1")
        self.assertEqual(code, 0)
        self.assertEqual(d.terminated, [(4242, False), (4242, True)])
        self.assertIn("forced", out)

    def test_stale_record_is_removed_without_killing(self):
        self.write_state(pid=777)
        d = FakeDeps(self.tmp, alive=set())
        code, out = self.run_cmd(d, "stop", "--port", str(PORT))
        self.assertEqual((code, d.terminated), (0, []))
        self.assertFalse(viewer.state_path(self.tmp, PORT).exists())

    def test_reused_pid_with_different_creation_time_is_not_killed(self):
        self.write_state(pid=4242, ctime=111)
        d = FakeDeps(self.tmp, alive={4242})
        d.ctimes[4242] = 222  # a different process now owns this pid
        code, out = self.run_cmd(d, "stop", "--port", str(PORT))
        self.assertEqual((code, d.terminated), (0, []))

    def test_corrupt_record_is_ignored(self):
        viewer.state_path(self.tmp, PORT).write_text("not json")
        d = FakeDeps(self.tmp, alive={1})
        code, _ = self.run_cmd(d, "stop", "--port", str(PORT))
        self.assertEqual((code, d.terminated), (0, []))

    def test_port_still_in_use_after_stop_is_an_error(self):
        self.write_state()
        d = FakeDeps(self.tmp, listening={PORT}, alive={4242})
        d.terminate = lambda pid, force: (d.terminated.append((pid, force)), d.alive.discard(pid))
        code, out = self.run_cmd(d, "stop", "--port", str(PORT))
        self.assertEqual(code, 1)
        self.assertIn("STILL IN USE", out)


class RealHelperSafetyTests(unittest.TestCase):
    def test_default_port_is_8080(self):
        self.assertEqual(viewer.build_parser().parse_args(["start"]).port, 8080)

    def test_no_name_or_port_based_kill_in_source(self):
        src = Path(viewer.__file__).read_text(encoding="utf-8")
        for bad in ("/IM", "pkill", "killall", "netstat", "wmic", "CommandLine"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
