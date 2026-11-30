"""Tests for .githooks/secrets_check.py and the pre-commit hook (stdlib unittest).

Every test uses a throwaway git repo with a fixture .env; the real repo .env is never read.
Run: python -m unittest discover -s .githooks/tests -v
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOOKS))
import secrets_check  # noqa: E402

SECRET = "hunter2-secret-value"
OTHER = "tok_9f8e7d6c5b"


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Repo:
    def __enter__(self) -> "Repo":
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name)
        git("init", "-q", cwd=self.path)
        self._old = os.getcwd()
        os.chdir(self.path)
        return self

    def __exit__(self, *exc) -> None:
        os.chdir(self._old)
        self._tmp.cleanup()

    def write(self, rel: str, content: str | bytes) -> None:
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode())

    def stage(self, rel: str, content: str | bytes) -> None:
        self.write(rel, content)
        git("add", "--", rel, cwd=self.path)


def check(env: dict | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = secrets_check.main(env=env if env is not None else {})
    return code, out.getvalue(), err.getvalue()


class ParseEnv(unittest.TestCase):
    def test_parses_keys_values_quotes_export_comments(self):
        text = "# c\nA=plainvalue\nexport B='single quoted'\nC=\"double quoted\"\nD=\n\nE = spaced  # tail\nbad line\n"
        self.assertEqual(
            secrets_check.parse_env(text),
            [("A", "plainvalue"), ("B", "single quoted"), ("C", "double quoted"), ("E", "spaced")],
        )

    def test_keys_with_dash_dot_and_bom_file(self):
        self.assertEqual(
            secrets_check.parse_env("my-key=dashvalue" + chr(10) + "my.key=dotvalue" + chr(10)),
            [("my-key", "dashvalue"), ("my.key", "dotvalue")],
        )

    def test_short_values_ignored(self):
        self.assertEqual(secrets_check.parse_env("A=12345\nB=123456\n"), [("B", "123456")])


class Check(unittest.TestCase):
    def test_no_env_exits_0(self):
        with Repo() as r:
            r.stage("a.txt", SECRET)
            self.assertEqual(check()[0], 0)

    def test_no_staged_files_exits_0(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            self.assertEqual(check()[0], 0)

    def test_hit_blocks_and_prints_key_and_path_not_value(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\nOTHER={OTHER}\n")
            r.stage("src/app.py", f'x = "{SECRET}"\n')
            code, out, err = check()
            self.assertNotEqual(code, 0)
            text = out + err
            self.assertIn("API_KEY", text)
            self.assertIn("src/app.py", text)
            self.assertNotIn(SECRET, text)
            self.assertNotIn("OTHER", text)

    def test_env_file_with_bom_first_key_checked(self):
        with Repo() as r:
            r.write(".env", bytes([0xEF, 0xBB, 0xBF]) + b"FIRST=" + SECRET.encode() + b"\r\n")
            r.stage("a.txt", SECRET)
            code, out, err = check()
            self.assertNotEqual(code, 0)
            self.assertIn("FIRST", out + err)

    def test_checks_staged_content_not_working_tree(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            r.stage("a.txt", f"leak {SECRET}")
            r.write("a.txt", "clean now")  # unstaged edit removes it, index still has it
            self.assertNotEqual(check()[0], 0)
            git("add", "a.txt", cwd=r.path)
            self.assertEqual(check()[0], 0)

    def test_binary_checked_as_bytes(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            r.stage("blob.bin", b"\x00\xff\x00" + SECRET.encode() + b"\x00\x01")
            self.assertNotEqual(check()[0], 0)

    def test_gitignored_env_variants_read_but_example_not(self):
        with Repo() as r:
            r.write(".gitignore", ".env*\n!.env.example\n")
            r.write(".env.example", "API_KEY=changeme-example\n")
            r.write(".env.local", f"LOCAL={OTHER}\n")
            r.stage("a.txt", "changeme-example")
            self.assertEqual(check()[0], 0)
            r.stage("b.txt", OTHER)
            code, out, err = check()
            self.assertNotEqual(code, 0)
            self.assertIn("LOCAL", out + err)

    def test_oversize_skipped_and_listed(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            r.stage("big.txt", SECRET + "x" * 200)
            code, out, err = check({"SECRETS_CHECK_MAX_BYTES": "100"})
            self.assertEqual(code, 0)
            self.assertIn("big.txt", out + err)
            self.assertIn("skipped", (out + err).lower())

    def test_override(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            r.stage("a.txt", SECRET)
            code, out, err = check({"SECRETS_CHECK": "0"})
            self.assertEqual(code, 0)
            self.assertNotIn(SECRET, out + err)

    def test_hook_does_not_modify_repo(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            r.stage("a.txt", SECRET)
            before = git("status", "--porcelain", cwd=r.path)
            check()
            self.assertEqual(git("status", "--porcelain", cwd=r.path), before)


@unittest.skipUnless(shutil.which("sh"), "sh not available")
class HookScript(unittest.TestCase):
    def test_pre_commit_runs_and_blocks(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            r.stage("a.txt", SECRET)
            p = subprocess.run(["sh", str(HOOKS / "pre-commit")], cwd=r.path, capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("API_KEY", p.stdout + p.stderr)
            self.assertNotIn(SECRET, p.stdout + p.stderr)
            env = {**os.environ, "SECRETS_CHECK": "0"}
            p = subprocess.run(["sh", str(HOOKS / "pre-commit")], cwd=r.path, capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 0)

    def test_pre_commit_is_lf(self):
        self.assertNotIn(b"\r", (HOOKS / "pre-commit").read_bytes())


if __name__ == "__main__":
    unittest.main()
