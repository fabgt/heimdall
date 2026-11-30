"""Start, stop and check the sandbox Tapo viewer. Standard library only.

    python sandbox/tapo-viewer/tools/viewer.py start [--port 8080] [--scenario real|unreachable|no-ffmpeg]
    python sandbox/tapo-viewer/tools/viewer.py status [--port 8080]
    python sandbox/tapo-viewer/tools/viewer.py stop [--port 8080]

Safety rules:
- stop only ends the server that this tool started, found by the PID recorded in a file under the temp dir.
  It never looks processes up by name or port and never kills anything else.
- start refuses when the port is already used by something this tool did not start.
- Nothing here prints the camera host, user, password or any process command line, and this tool never reads
  the repository .env (the server does that itself in the "real" scenario).
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "server.py"
LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8080
START_TIMEOUT = 20.0
STOP_GRACE = 8.0
SCENARIOS = ("real", "unreachable", "no-ffmpeg")
STATUS_FIELDS = ("ffmpeg", "configured", "camera_reachable", "ptz")
IS_WINDOWS = os.name == "nt"


# ---- PATH -------------------------------------------------------------------------------------------------

def registry_path() -> list[str]:
    """Machine then User PATH entries from the Windows registry (empty list elsewhere)."""
    if not IS_WINDOWS:
        return []
    import winreg
    out: list[str] = []
    for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, sub) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
        except OSError:
            continue
        out += [os.path.expandvars(p) for p in str(value).split(os.pathsep) if p]
    return out


def merge_path(current: str, extra: list[str]) -> str:
    """Current entries first, then registry entries not yet present (no duplicates)."""
    seen, merged = set(), []
    for p in [e for e in current.split(os.pathsep) if e] + extra:
        k = os.path.normcase(os.path.normpath(p))
        if k not in seen:
            seen.add(k)
            merged.append(p)
    return os.pathsep.join(merged)


def strip_ffmpeg(path: str, isfile=os.path.isfile) -> str:
    """Remove every PATH entry that contains an ffmpeg executable."""
    names = ("ffmpeg.exe", "ffmpeg")
    keep = [p for p in path.split(os.pathsep) if p and not any(isfile(os.path.join(p, n)) for n in names)]
    return os.pathsep.join(keep)


def build_env(scenario: str, port: int, base: dict, tmpdir: str, reg_path=registry_path, isfile=os.path.isfile):
    """Return (env, extra server args). Reads no file; the scenarios bypass the repo .env entirely."""
    env = dict(base)
    env["PATH"] = merge_path(env.get("PATH", ""), reg_path())
    args: list[str] = []
    if scenario in ("unreachable", "no-ffmpeg"):
        for k in [k for k in env if k.startswith("TAPO_")]:
            del env[k]  # includes the TAPO_CAM_* aliases
        missing = str(Path(tmpdir) / f"heimdall-tapo-viewer-{port}-no-such.env")
        env.update(TAPO_HOST="127.0.0.1", TAPO_USER="dummy", TAPO_PASSWORD="dummy-password", TAPO_ENV_FILE=missing)
        args = ["--env-file", missing]
    if scenario == "no-ffmpeg":
        env["PATH"] = strip_ffmpeg(env["PATH"], isfile)
    return env, args


# ---- OS helpers (replaced in tests) -----------------------------------------------------------------------

def pid_alive(pid: int) -> bool:
    if IS_WINDOWS:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def process_create_time(pid: int):
    """Creation time as an int on Windows (guards against PID reuse), else None."""
    if not IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        c, e, k, u = (wintypes.FILETIME() for _ in range(4))
        if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        return (c.dwHighDateTime << 32) | c.dwLowDateTime
    finally:
        k32.CloseHandle(h)


def terminate(pid: int, force: bool) -> None:
    """Ask (or force) the given pid to end. On Windows /T also ends its ffmpeg children."""
    if IS_WINDOWS:
        cmd = ["taskkill", "/PID", str(int(pid)), "/T"] + (["/F"] if force else [])
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)


def count_ffmpeg() -> int:
    """Number of running ffmpeg processes (a count only; never names or command lines). -1 if unknown."""
    try:
        if IS_WINDOWS:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ffmpeg.exe", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, check=False).stdout
            return sum(1 for line in out.splitlines() if line.lower().startswith('"ffmpeg.exe"'))
        out = subprocess.run(["pgrep", "-x", "ffmpeg"], capture_output=True, text=True, check=False).stdout
        return len(out.split())
    except OSError:
        return -1


def can_connect(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def other_addresses() -> list[str]:
    """This machine's non-loopback IPv4 addresses (to prove the server does not answer on them)."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    return sorted({i[4][0] for i in infos if not i[4][0].startswith("127.")})


def fetch_status(port: int, timeout: float = 2.0):
    try:
        with urllib.request.urlopen(f"http://{LOOPBACK}:{port}/api/status", timeout=timeout) as r:
            data = json.loads(r.read())
            return data if isinstance(data, dict) else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def spawn(argv: list[str], env: dict, log_path: str):
    flags = 0
    if IS_WINDOWS:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008 | 0x08000000  # DETACHED_PROCESS | CREATE_NO_WINDOW
    with open(log_path, "wb") as log:
        return subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, shell=False,
                                creationflags=flags, start_new_session=not IS_WINDOWS)


class Deps:
    """Everything that touches the OS; tests pass a fake."""
    pid_alive = staticmethod(pid_alive)
    create_time = staticmethod(process_create_time)
    terminate = staticmethod(terminate)
    count_ffmpeg = staticmethod(count_ffmpeg)
    can_connect = staticmethod(can_connect)
    other_addresses = staticmethod(other_addresses)
    fetch_status = staticmethod(fetch_status)
    spawn = staticmethod(spawn)
    reg_path = staticmethod(registry_path)
    sleep = staticmethod(time.sleep)
    clock = staticmethod(time.monotonic)
    environ = staticmethod(lambda: dict(os.environ))
    tmpdir = staticmethod(tempfile.gettempdir)


# ---- state file -------------------------------------------------------------------------------------------

def state_path(tmpdir: str, port: int) -> Path:
    return Path(tmpdir) / f"heimdall-tapo-viewer-{port}.json"


def read_state(d, port: int):
    try:
        data = json.loads(state_path(d.tmpdir(), port).read_text(encoding="utf-8"))
        return data if isinstance(data.get("pid"), int) and data.get("port") == port else None
    except (OSError, ValueError, AttributeError):
        return None


def owned_alive(d, st) -> bool:
    """True if the recorded process is still the one this tool started (alive, same creation time)."""
    if not st or not d.pid_alive(st["pid"]):
        return False
    saved = st.get("ctime")
    return saved is None or d.create_time(st["pid"]) in (None, saved)


def clear_state(d, port: int) -> None:
    try:
        state_path(d.tmpdir(), port).unlink()
    except OSError:
        pass


# ---- commands ---------------------------------------------------------------------------------------------

def cmd_start(a, d, out=print) -> int:
    port = a.port
    st = read_state(d, port)
    if owned_alive(d, st):
        out(f"already running on port {port} (started by this tool, pid {st['pid']}).")
        return 0
    if st:
        clear_state(d, port)  # stale record: its process is gone
    if d.can_connect(LOOPBACK, port):
        out(f"error: port {port} is already in use by a process this tool did not start; refusing to start. "
            "Use another --port. Nothing was changed.")
        return 1
    env, extra = build_env(a.scenario, port, d.environ(), d.tmpdir(), d.reg_path)
    log = str(Path(d.tmpdir()) / f"heimdall-tapo-viewer-{port}.log")
    proc = d.spawn([sys.executable, str(SERVER), "--port", str(port)] + extra, env, log)
    state = {"pid": proc.pid, "port": port, "scenario": a.scenario, "ctime": d.create_time(proc.pid)}
    state_path(d.tmpdir(), port).write_text(json.dumps(state), encoding="utf-8")
    deadline = d.clock() + a.timeout
    while d.clock() < deadline:
        if proc.poll() is not None:
            clear_state(d, port)
            out(f"error: the server exited during start (exit code {proc.poll()}). Log: {log}")
            return 1
        if d.fetch_status(port) is not None:
            out(f"started on http://{LOOPBACK}:{port}/ (pid {proc.pid}, scenario {a.scenario}).")
            return 0
        d.sleep(0.25)
    out(f"error: no answer from /api/status within {a.timeout:g} s. The server (pid {proc.pid}) was left running; "
        f"run 'stop' to end it. Log: {log}")
    return 1


def cmd_status(a, d, out=print) -> int:
    port = a.port
    st = read_state(d, port)
    mine = owned_alive(d, st)
    listening = d.can_connect(LOOPBACK, port)
    out(f"port {port}: {'listening' if listening else 'not listening'} on {LOOPBACK}")
    out("owner: " + (f"started by this tool (pid {st['pid']}, scenario {st.get('scenario', 'real')})" if mine
                     else "not started by this tool" if listening else "none"))
    if listening:
        exposed = [ip for ip in d.other_addresses() if d.can_connect(ip, port)]
        out("loopback only: " + ("NO, also reachable on another address" if exposed
                                 else "yes (no other local address accepts connections)"))
        s = d.fetch_status(port)
        if s is None:
            out("api/status: no valid answer")
        else:
            for f in STATUS_FIELDS:
                out(f"  {f}: {s.get(f)}")
    out(f"ffmpeg processes: {d.count_ffmpeg()}")
    return 0


def cmd_stop(a, d, out=print) -> int:
    port = a.port
    st = read_state(d, port)
    if not st:
        out(f"nothing to stop: no viewer recorded by this tool for port {port}. "
            "Processes started another way are never touched.")
        return 0
    if not owned_alive(d, st):
        clear_state(d, port)
        out(f"the recorded viewer (pid {st['pid']}) is no longer running; record removed.")
        return 0
    pid = st["pid"]
    before = d.count_ffmpeg()
    d.terminate(pid, False)
    deadline = d.clock() + a.grace
    while d.clock() < deadline and d.pid_alive(pid):
        d.sleep(0.2)
    forced = False
    if d.pid_alive(pid):
        forced = True
        d.terminate(pid, True)
        deadline = d.clock() + 5
        while d.clock() < deadline and d.pid_alive(pid):
            d.sleep(0.2)
    if d.pid_alive(pid):
        out(f"error: pid {pid} did not end.")
        return 1
    clear_state(d, port)
    free = not d.can_connect(LOOPBACK, port)
    out(f"stopped pid {pid} ({'forced' if forced else 'gracefully'}); port {port} is {'free' if free else 'STILL IN USE'}.")
    out(f"ffmpeg processes: before {before}, after {d.count_ffmpeg()}")
    return 0 if free else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("start", "stop", "status"):
        s = sub.add_parser(name)
        s.add_argument("--port", type=int, default=DEFAULT_PORT)
        if name == "start":
            s.add_argument("--scenario", choices=SCENARIOS, default="real")
            s.add_argument("--timeout", type=float, default=START_TIMEOUT, help="seconds to wait for /api/status")
        if name == "stop":
            s.add_argument("--grace", type=float, default=STOP_GRACE, help="seconds to wait before forcing")
    return p


def main(argv=None, d=None, out=print) -> int:
    a = build_parser().parse_args(argv)
    return {"start": cmd_start, "stop": cmd_stop, "status": cmd_status}[a.command](a, d or Deps(), out)


if __name__ == "__main__":
    sys.exit(main())
