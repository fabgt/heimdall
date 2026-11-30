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

    def test_multiline_double_quoted_value_checked_per_line(self):
        text = 'PEM="-----BEGIN KEY-----\nabcdef123456\nxy\n-----END KEY-----"\nNEXT=nextvalue1\n'
        self.assertEqual(
            secrets_check.parse_env(text),
            [("PEM", "-----BEGIN KEY-----"), ("PEM", "abcdef123456"), ("PEM", "-----END KEY-----"), ("NEXT", "nextvalue1")],
        )

    def test_multiline_single_quoted_and_crlf(self):
        text = "K='first-line-val\r\nsecond-line-val'\r\nZ=zzzzzzz\r\n"
        self.assertEqual(
            secrets_check.parse_env(text),
            [("K", "first-line-val"), ("K", "second-line-val"), ("Z", "zzzzzzz")],
        )

    def test_continuation_lines_are_not_keys(self):
        text = 'PEM="line one here\nFAKE=notakeyvalue\nend"\n'
        self.assertEqual({k for k, _ in secrets_check.parse_env(text)}, {"PEM"})

    def test_unclosed_quote_does_not_swallow_following_keys(self):
        text = 'A="unclosed-value\nB=bbbbbbbb\n'
        self.assertEqual(secrets_check.parse_env(text), [("A", "unclosed-value"), ("B", "bbbbbbbb")])

    def test_ignore_same_line_after_value(self):
        text = "A=aaaaaaaa # secrets-check: ignore\nB=bbbbbbbb\n"
        self.assertEqual(secrets_check.parse_env(text), [("B", "bbbbbbbb")])

    def test_ignore_same_line_after_quoted_value(self):
        text = 'A="aaa # aaaa"  # secrets-check: ignore\nB=bbbbbbbb\n'
        self.assertEqual(secrets_check.parse_env(text), [("B", "bbbbbbbb")])

    def test_ignore_line_above_applies_to_next_line_only(self):
        text = "# secrets-check: ignore\nA=aaaaaaaa\nB=bbbbbbbb\n"
        self.assertEqual(secrets_check.parse_env(text), [("B", "bbbbbbbb")])
        text = "# secrets-check: ignore\n\nA=aaaaaaaa\n"
        self.assertEqual(secrets_check.parse_env(text), [("A", "aaaaaaaa")])

    def test_ignore_line_above_multiline_value(self):
        text = '# secrets-check: ignore\nA="aaaaaaaa\nbbbbbbbb"\nC=cccccccc\n'
        self.assertEqual(secrets_check.parse_env(text), [("C", "cccccccc")])

    def test_ignore_comment_never_part_of_value(self):
        # without leading whitespace the '#' belongs to the value (dotenv rule), key not ignored
        self.assertEqual(
            secrets_check.parse_env("A=aaaaaaaa#secrets-check: ignore\n"),
            [("A", "aaaaaaaa#secrets-check: ignore")],
        )
        # inside quotes it is value text, not an ignore
        self.assertEqual(
            secrets_check.parse_env('A="aaaaaaaa # secrets-check: ignore"\n'),
            [("A", "aaaaaaaa # secrets-check: ignore")],
        )
        # a different comment is not an ignore, and is stripped from the value
        self.assertEqual(secrets_check.parse_env("A=aaaaaaaa # note\n"), [("A", "aaaaaaaa")])

    def test_quoted_value_containing_hash_works(self):
        self.assertEqual(secrets_check.parse_env('A="pa#ss word#1"\n'), [("A", "pa#ss word#1")])
        self.assertEqual(secrets_check.parse_env("A='pa #ss' # trailing\n"), [("A", "pa #ss")])

    def test_keys_with_dash_and_dot(self):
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

    def test_runs_from_subdirectory(self):
        with Repo() as r:
            r.write(".gitignore", ".env*\n!.env.example\n")
            r.write(".env.example", "API_KEY=changeme-example\n")
            r.write(".env.local", f"LOCAL={OTHER}\n")
            r.stage("sub/a.txt", "changeme-example")
            os.chdir(r.path / "sub")
            self.assertEqual(check()[0], 0)
            r.stage("sub/b.txt", OTHER)
            self.assertNotEqual(check()[0], 0)

    def test_type_change_symlink_to_file_scanned(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            link = subprocess.run(
                ["git", "hash-object", "-w", "--stdin"], cwd=r.path, input="target.txt",
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            git("update-index", "--add", "--cacheinfo", f"120000,{link},l", cwd=r.path)
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "link", cwd=r.path)
            git("rm", "-q", "--cached", "l", cwd=r.path)
            r.stage("l", SECRET)  # now a regular file: a T entry
            self.assertIn("T\tl", git("diff", "--cached", "--name-status", cwd=r.path))
            code, out, err = check()
            self.assertNotEqual(code, 0)
            self.assertIn("API_KEY", out + err)

    def test_submodule_entry_skipped(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            git("update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",sm", cwd=r.path)
            self.assertEqual(check()[0], 0)

    def test_ignored_key_line_above_not_checked_other_keys_still_are(self):
        with Repo() as r:
            r.write(".env", f"# secrets-check: ignore\nPUBLIC_ID={SECRET}\nTOKEN={OTHER}\n")
            r.stage("a.txt", SECRET)
            self.assertEqual(check()[0], 0)
            r.stage("b.txt", OTHER)
            code, out, err = check()
            self.assertNotEqual(code, 0)
            self.assertIn("TOKEN", out + err)
            self.assertNotIn("PUBLIC_ID", out + err)

    def test_ignored_key_same_line_not_checked(self):
        with Repo() as r:
            r.write(".env", f"PUBLIC_ID={SECRET} # secrets-check: ignore\nTOKEN={OTHER}\n")
            r.stage("a.txt", SECRET)
            self.assertEqual(check()[0], 0)
            r.stage("b.txt", "secrets-check: ignore")  # comment text is not a value
            self.assertEqual(check()[0], 0)
            r.stage("c.txt", OTHER)
            self.assertNotEqual(check()[0], 0)

    def test_multiline_value_lines_found_in_staged_file(self):
        with Repo() as r:
            r.write(".env", 'PEM="-----BEGIN KEY-----\nMIIBVQIBADANBgkq\n-----END KEY-----"\n')
            r.stage("a.txt", "x MIIBVQIBADANBgkq y")
            code, out, err = check()
            self.assertNotEqual(code, 0)
            self.assertIn("PEM", out + err)

    def test_all_blobs_read_by_one_cat_file_process(self):
        with Repo() as r:
            r.write(".env", f"API_KEY={SECRET}\n")
            for i in range(60):
                r.stage(f"d/f{i}.txt", f"content {i}")
            r.stage("d/leak.txt", SECRET)
            calls = []
            real_popen, real_run = subprocess.Popen, subprocess.run
            def spy_popen(args, *a, **k):
                calls.append(list(args))
                return real_popen(args, *a, **k)
            def spy_run(args, *a, **k):
                calls.append(list(args))
                return real_run(args, *a, **k)
            subprocess.Popen, subprocess.run = spy_popen, spy_run
            try:
                code, out, err = check()
            finally:
                subprocess.Popen, subprocess.run = real_popen, real_run
            self.assertNotEqual(code, 0)
            self.assertIn("d/leak.txt", out + err)
            self.assertEqual(sum(1 for c in calls if "cat-file" in c), 1)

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
