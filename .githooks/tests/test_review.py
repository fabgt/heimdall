"""Tests for .githooks/review.py (stdlib unittest, no model calls).

Run: python -m unittest discover -s .githooks/tests -v
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review  # noqa: E402


def run(*args: str, cwd: Path) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class TempRepo:
    """A throwaway git repo; the process cwd is moved into it for the duration."""

    def __enter__(self) -> TempRepo:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name)
        self._old_cwd = os.getcwd()
        run("git", "init", "-q", "-b", "main", cwd=self.path)
        run("git", "config", "user.email", "t@example.com", cwd=self.path)
        run("git", "config", "user.name", "Test", cwd=self.path)
        run("git", "config", "commit.gpgsign", "false", cwd=self.path)
        os.chdir(self.path)
        return self

    def __exit__(self, *exc) -> None:
        os.chdir(self._old_cwd)
        self._tmp.cleanup()

    def commit(self, files: dict[str, str], message: str = "change") -> str:
        for name, content in files.items():
            p = self.path / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        run("git", "add", "-A", cwd=self.path)
        run("git", "commit", "-q", "-m", message, cwd=self.path)
        return run("git", "rev-parse", "HEAD", cwd=self.path)


def finding(severity: str = "minor", **kw) -> dict:
    base = {"severity": severity, "category": "c", "file": "app.py", "line": 1, "title": "t", "code": "",
            "problem": "p", "suggestion": "s", "requirement": ""}
    return {**base, **kw}


def deep_result(*findings: dict) -> dict:
    return {"summary": "s", "findings": list(findings), "positives": [], "not_checked": [], "questions": []}


META = {"model": "test", "cost": 0.0, "seconds": 0, "tokens_in": 0, "tokens_out": 0}


def quiet(fn, *args, **kwargs):
    """Call fn with stdout/stderr captured; returns (result, stdout)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        result = fn(*args, **kwargs)
    return result, out.getvalue()


# ----------------------------------------------------------------- pure functions

class TrivialDocRule(unittest.TestCase):
    def test_allowlist(self):
        cases = {
            "docs/guide.md": True, "docs/a/b.rst": True, "services/map-service/README.md": True,
            "services/x/requirements.txt": False, "docs/notes.txt": False, "README.md": False,
            "services/x/AGENTS.md": False, "docs/CLAUDE.md": False, ".github/copilot-instructions.md": False,
            ".claude/skills/x/SKILL.md": False, "agentic-factory/runbooks/r.md": False,
            "services/x/docs/README.md": False, "LICENSE": False, "docs/img.png": False,
            "docs/adr/0001-use-nats.md": False, "docs/design/milestones.md": False,
            "docs/infra/open-questions.md": False, "docs/testing/strategy.md": False,
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(review.is_trivial_doc(path), expected)

    def test_rule_triage(self):
        f = lambda p, n=5: {"path": p, "added": n, "deleted": 0, "binary": False}  # noqa: E731
        self.assertEqual(review.rule_triage([])["decision"], "merge")
        self.assertEqual(review.rule_triage([f("docs/a.md"), f("services/x/README.md")])["decision"], "merge")
        self.assertIsNone(review.rule_triage([f("docs/a.md"), f("services/x/requirements.txt")]))
        self.assertIsNone(review.rule_triage([f("docs/a.md", review.TRIVIAL_MAX_LINES + 1)]))
        self.assertIsNone(review.rule_triage([{**f("docs/a.md"), "binary": True}]))


class JsonFromText(unittest.TestCase):
    def test_fenced_bare_and_none(self):
        self.assertEqual(review.json_from_text('x\n```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(review.json_from_text('result: {"a": {"b": 2}} done'), {"a": {"b": 2}})
        self.assertIsNone(review.json_from_text("no json here"))
        self.assertIsNone(review.json_from_text("```json\n[1, 2]\n```"))


class Normalize(unittest.TestCase):
    def test_triage_falls_back_to_safe_values(self):
        t = review.normalize_triage({"decision": "maybe", "risk": None, "changes": "one"})
        self.assertEqual((t["decision"], t["risk"], t["changes"], t["questions"]), ("deep-review", "medium", ["one"], []))
        self.assertTrue(t["reason"])

    def test_deep_coerces_findings(self):
        d = review.normalize_deep({"findings": [
            {"severity": "BLOCKER", "line": "abc"}, {"severity": "question", "title": "Intended?"},
            "junk", {"severity": "Major", "line": "12"}, {"severity": "nit", "line": -3}]})
        self.assertEqual([f["severity"] for f in d["findings"]], ["major", "major", "nit"])  # unknown -> major
        self.assertEqual([f["line"] for f in d["findings"]], [0, 12, 0])
        self.assertEqual(d["questions"], ["Intended?"])
        for f in d["findings"]:
            for key in ("file", "title", "code", "problem", "suggestion", "requirement", "category"):
                self.assertIsInstance(f[key], str)


class Rendering(unittest.TestCase):
    ctx = {"event": "manual", "range": "a..b", "branch": "main", "date": "2026-01-01 00:00",
           "commits": [{"short": "abc1234", "author": "<me>", "subject": "x"}],
           "files": [{"path": "app.py", "status": "modified", "added": 1, "deleted": 0, "binary": False}],
           "deep_command": "sh .githooks/review.sh manual a b"}

    def test_deep_escapes_and_handles_odd_findings(self):
        r = review.normalize_deep(deep_result(finding("critical", code="<script>alert(1)</script>"),
                                              finding("minor", file="", line=0, requirement="UPD-04")))
        html_out = review.render_deep(self.ctx, r, META, {"critical": 1, "major": 0, "minor": 1, "nit": 0}, "blocking")
        self.assertNotIn("<script>", html_out)
        self.assertIn("&lt;script&gt;", html_out)
        self.assertIn("&lt;me&gt;", html_out)
        self.assertIn("UPD-04", html_out)

    def test_triage_shows_command_only_for_deep_review(self):
        deep = review.render_triage(self.ctx, review.triage_result("deep-review", "high", "r"), META)
        merge = review.render_triage(self.ctx, review.triage_result("merge", "low", "r"), META)
        self.assertIn("review.sh manual", deep)
        self.assertNotIn("review.sh manual", merge)


class ModelGuard(unittest.TestCase):
    def test_fable_needs_explicit_opt_in(self):
        with mock.patch.dict(os.environ, {"REVIEW_MODEL": "fable"}, clear=False):
            os.environ.pop("ALLOW_FABLE", None)
            self.assertEqual(review.pick_model("deep"), "opus")
            with mock.patch.dict(os.environ, {"ALLOW_FABLE": "1"}):
                self.assertEqual(review.pick_model("deep"), "fable")

    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TRIAGE_MODEL", None)
            os.environ.pop("REVIEW_MODEL", None)
            self.assertEqual(review.pick_model("triage"), "sonnet")
            self.assertEqual(review.pick_model("deep"), "opus")


# ------------------------------------------------------------- repo-based tests

class RepoTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for var in ("SKIP_REVIEW", "FORCE_REVIEW", "REVIEW_BLOCK"):
            os.environ.pop(var, None)
        self.repo = TempRepo().__enter__()
        self.base = self.repo.commit({"app.py": "print(1)\n"}, "init")

    def tearDown(self):
        self.repo.__exit__()
        self.env.stop()

    def fake_agent(self, result: dict):
        calls = []

        def _run_agent(mode, prompt, log_path):
            calls.append((mode, prompt))
            return result, META
        return mock.patch.object(review, "run_agent", _run_agent), calls

    def test_write_atomic_leaves_no_temp_files(self):
        target = self.repo.path / "x.json"
        review.write_atomic(target, "{}")
        review.write_atomic(target, '{"a": 1}')
        self.assertEqual(json.loads(target.read_text()), {"a": 1})
        self.assertEqual([p.name for p in self.repo.path.glob("x.json*")], ["x.json"])

    def test_write_atomic_cleans_up_on_failure(self):
        target = self.repo.path / "y.json"
        with mock.patch.object(review.os, "replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                review.write_atomic(target, "{}")
        self.assertEqual(list(self.repo.path.glob("y.json*")), [])

    def test_capped_diff_excludes_locks_and_puts_code_first(self):
        head = self.repo.commit({"docs/a.md": "doc\n", "poetry.lock": "lock\n", "z.py": "code\n"})
        diff, skipped = review.capped_diff(self.base, head, 10_000)
        self.assertNotIn("poetry.lock", diff)
        self.assertLess(diff.index("z.py"), diff.index("docs/a.md"))
        self.assertEqual(skipped, [])
        _, skipped = review.capped_diff(self.base, head, 1)
        self.assertEqual(set(skipped), {"z.py", "docs/a.md"})

    def test_all_triaged_trivial_handles_missing_and_corrupt_cache(self):
        sha = self.repo.commit({"docs/a.md": "x\n"})
        self.assertFalse(review.all_triaged_trivial([sha]))
        review.cache_path(sha).write_text('{"decision": "mer', encoding="utf-8")
        self.assertFalse(review.all_triaged_trivial([sha]))
        review.cache_path(sha).write_text('{"decision": "merge"}', encoding="utf-8")
        self.assertTrue(review.all_triaged_trivial([sha]))

    def test_post_commit_triages_the_given_sha_not_head(self):
        first = self.repo.commit({"docs/a.md": "x\n"}, "docs")
        self.repo.commit({"app.py": "print(2)\n"}, "code")  # HEAD moved on
        quiet(review.hook_post_commit, first)
        cached = json.loads(review.cache_path(first).read_text(encoding="utf-8"))
        self.assertEqual(cached["decision"], "merge")  # decided by rules, no model call

    def test_triage_without_rule_calls_agent_and_caches(self):
        head = self.repo.commit({"app.py": "print(3)\n"})
        patcher, calls = self.fake_agent(review.triage_result("deep-review", "medium", "logic change"))
        with patcher:
            summary, out = quiet(review.run_review, "post-commit", self.base, head, "triage")
        self.assertEqual(len(calls), 1)
        self.assertIn("TRIAGE: decision=deep-review", out)
        self.assertEqual(json.loads(review.cache_path(head).read_text(encoding="utf-8"))["decision"], "deep-review")

    def test_deep_review_is_cached_per_range(self):
        head = self.repo.commit({"app.py": "print(4)\n"})
        patcher, calls = self.fake_agent(deep_result(finding("major")))
        with patcher:
            first, _ = quiet(review.run_review, "pre-push", self.base, head, "deep")
            second, out = quiet(review.run_review, "pre-push", self.base, head, "deep")
            self.assertEqual(len(calls), 1)
            self.assertEqual(first, second)
            self.assertIn("verdict=changes-requested", out)
            with mock.patch.dict(os.environ, {"FORCE_REVIEW": "1"}):
                quiet(review.run_review, "pre-push", self.base, head, "deep")
            self.assertEqual(len(calls), 2)

    def pre_push(self, head: str, result: dict, **env) -> tuple[int, int]:
        patcher, calls = self.fake_agent(result)
        stdin = io.StringIO(f"refs/heads/main {head} refs/heads/main {self.base}\n")
        with patcher, mock.patch.object(sys, "stdin", stdin), mock.patch.dict(os.environ, env):
            code, _ = quiet(review.hook_pre_push, "origin")
        return code, len(calls)

    def test_pre_push_blocks_critical_by_default(self):
        head = self.repo.commit({"app.py": "print(5)\n"})
        self.assertEqual(self.pre_push(head, deep_result(finding("critical"))), (1, 1))

    def test_blocking_verdict_survives_locked_latest_html(self):
        head = self.repo.commit({"app.py": "print(8)\n"})
        real = review.write_atomic

        def flaky(path, text):
            if path.name == "latest.html":
                raise PermissionError("file is open in a viewer")
            return real(path, text)
        with mock.patch.object(review, "write_atomic", flaky):
            self.assertEqual(self.pre_push(head, deep_result(finding("critical")))[0], 1)

    def test_blocking_verdict_survives_report_write_failure(self):
        head = self.repo.commit({"app.py": "print(9)\n"})
        with mock.patch.object(review, "write_atomic", side_effect=OSError("disk full")):
            self.assertEqual(self.pre_push(head, deep_result(finding("critical")))[0], 1)

    def test_error_in_later_ref_keeps_earlier_block(self):
        head = self.repo.commit({"app.py": "print(10)\n"})
        real_run_review = review.run_review
        calls = {"n": 0}

        def run_review(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise ValueError("boom")
            return real_run_review(*args, **kwargs)
        patcher, _ = self.fake_agent(deep_result(finding("critical")))
        two_refs = (f"refs/heads/main {head} refs/heads/main {self.base}\n"
                    f"refs/heads/other {head} refs/heads/other {self.base}\n")
        with patcher, mock.patch.object(review, "run_review", run_review),                 mock.patch.object(sys, "stdin", io.StringIO(two_refs)):
            code, _ = quiet(review.hook_pre_push, "origin")
        self.assertEqual(code, 1)

    def test_pre_push_block_can_be_disabled(self):
        head = self.repo.commit({"app.py": "print(6)\n"})
        self.assertEqual(self.pre_push(head, deep_result(finding("critical")), REVIEW_BLOCK="0")[0], 0)

    def test_pre_push_does_not_block_major(self):
        head = self.repo.commit({"app.py": "print(7)\n"})
        self.assertEqual(self.pre_push(head, deep_result(finding("major")))[0], 0)

    def test_pre_push_skips_when_all_commits_trivial(self):
        head = self.repo.commit({"docs/a.md": "x\n"})
        quiet(review.hook_post_commit, head)
        self.assertEqual(self.pre_push(head, deep_result(finding("critical"))), (0, 0))

    def test_pre_push_ignores_branch_deletion(self):
        stdin = io.StringIO(f"(delete) {review.ZERO_SHA} refs/heads/old {self.base}\n")
        patcher, calls = self.fake_agent(deep_result())
        with patcher, mock.patch.object(sys, "stdin", stdin):
            code, _ = quiet(review.hook_pre_push, "origin")
        self.assertEqual((code, len(calls)), (0, 0))

    def test_hook_never_fails_on_internal_errors(self):
        with mock.patch.object(review, "hook_post_commit", side_effect=ValueError("boom")):
            code, _ = quiet(review.main, ["hook", "post-commit", self.base])
        self.assertEqual(code, 0)
        with mock.patch.object(review, "run_review", side_effect=KeyError("boom")):
            code, _ = quiet(review.main, ["run", "manual", self.base, self.base])
        self.assertEqual(code, 2)


class TaskVerdicts(unittest.TestCase):
    """The pre-push review closes or sends back tasks that code-reviewer verifies."""

    TASKS_PY = Path(__file__).resolve().parents[2] / "tools" / "tasks" / "tasks.py"

    fake_agent = RepoTests.fake_agent
    pre_push = RepoTests.pre_push
    tearDown = RepoTests.tearDown

    def setUp(self):
        RepoTests.setUp(self)
        self.base = self.repo.commit({"tools/tasks/tasks.py": self.TASKS_PY.read_text(encoding="utf-8"),
                                      ".gitignore": ".reviews/\n"}, "board")
        self.tasks = review.task_module()
        root = self.repo.path
        for owner, title in (("infra-architect", "Bus config"), ("senior-developer", "Ingest"),
                             ("infra-architect", "Untouched")):
            quiet(self.tasks.main, ["--root", str(root), "new", "--owner", owner, "--from", "human", "--title", title])
        for task_id in ("T-0001", "T-0002", "T-0003"):
            quiet(self.tasks.main, ["--root", str(root), "set", task_id, "--status", "review"])
        path = self.tasks.find(root, "T-0001").path
        path.write_text(path.read_text(encoding="utf-8").replace(
            "- [ ] <Observable", "- [ ] Bus retains 24 h of events\n- [ ] <Observable"), encoding="utf-8")
        self.base = self.repo.commit({}, "tasks in review")

    def status(self, task_id: str) -> str:
        return self.tasks.find(self.repo.path, task_id)["status"]

    def verdict(self, *findings, met=True) -> dict:
        r = deep_result(*findings)
        r["tasks"] = [{"id": "T-0001", "criteria_met": met, "note": "retention set to 24 h"},
                      {"id": "T-0002", "criteria_met": True, "note": "tester's task"},
                      {"id": "bogus", "criteria_met": True, "note": "ignored"}]
        return r

    def test_prompt_lists_only_referenced_code_reviewer_tasks_in_review(self):
        head = self.repo.commit({"app.py": "print(2)\n"}, "T-0001 T-0002: configure the bus")
        prompt = review.build_prompt("deep", "pre-push", self.base, head, [], [])
        self.assertIn("T-0001: Bus config", prompt)
        self.assertIn("Bus retains 24 h of events", prompt)
        self.assertNotIn("T-0002", prompt.split("Tasks to verify", 1)[1].split("Diff:")[0])  # tester verifies it
        self.assertNotIn("T-0003", prompt)  # not referenced
        self.assertNotIn("Tasks to verify", review.build_prompt("triage", "x", self.base, head, [], []))

    def test_clean_review_closes_the_task(self):
        head = self.repo.commit({"app.py": "print(3)\n"}, "Configure bus (T-0001)")
        self.assertEqual(self.pre_push(head, self.verdict(finding("minor")))[0], 0)
        self.assertEqual([self.status(i) for i in ("T-0001", "T-0002", "T-0003")], ["done", "review", "review"])
        self.assertIn("closed by code-reviewer", self.tasks.find(self.repo.path, "T-0001").body)

    def test_major_finding_or_unmet_criteria_send_it_back(self):
        head = self.repo.commit({"app.py": "print(4)\n"}, "T-0001")
        self.pre_push(head, self.verdict(finding("major")))
        self.assertEqual(self.status("T-0001"), "open")
        self.assertIn("1 major", self.tasks.find(self.repo.path, "T-0001").body)
        quiet(self.tasks.main, ["--root", str(self.repo.path), "set", "T-0001", "--status", "review"])
        head = self.repo.commit({"app.py": "print(5)\n"}, "T-0001 again")
        self.pre_push(head, self.verdict(met=False))
        self.assertEqual(self.status("T-0001"), "open")

    def push_capturing_log(self, head: str, result: dict) -> tuple[int, str]:
        patcher, calls = self.fake_agent(result)
        err = io.StringIO()
        stdin = io.StringIO(f"refs/heads/main {head} refs/heads/main {self.base}\n")
        with patcher, mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            review.hook_pre_push("origin")
        return len(calls), err.getvalue()

    def test_trivial_push_with_a_task_to_verify_forces_the_deep_review(self):
        head = self.repo.commit({"docs/a.md": "x\n"}, "T-0001: design note")
        quiet(review.hook_post_commit, head)
        calls, err = self.push_capturing_log(head, self.verdict())
        self.assertEqual(calls, 1)
        self.assertIn("running the deep review", err)
        self.assertEqual(self.status("T-0001"), "done")
        undo = err.split("git checkout -- ", 1)[1].splitlines()[0]  # warning in case the push is rejected
        self.assertEqual(undo.split(), [self.tasks.find(self.repo.path, "T-0001").path.relative_to(
            self.repo.path).as_posix()])  # only the file the hook changed
        self.base = self.repo.commit({}, "record closed task")  # the push range starts after this
        head = self.repo.commit({"docs/c.md": "z\n"}, "no task here")
        quiet(review.hook_post_commit, head)
        self.assertTrue(review.all_triaged_trivial([head]))
        self.assertEqual(self.push_capturing_log(head, self.verdict())[0], 0)  # no task: skipped as before

    def test_listed_task_without_verdict_is_reported(self):
        head = self.repo.commit({"app.py": "print(10)\n"}, "T-0001")
        r = deep_result()
        r["tasks"] = []
        calls, err = self.push_capturing_log(head, r)
        self.assertIn("no verdict for T-0001", err)
        self.assertEqual(self.status("T-0001"), "review")
        latest = (self.repo.path / ".reviews/latest.html").read_text(encoding="utf-8")
        self.assertIn("T-0001: no verdict from the reviewer", latest)

    def test_verdicts_for_unlisted_tasks_are_ignored(self):
        head = self.repo.commit({"app.py": "print(7)\n"}, "T-0001 only")  # T-0003 is in review but not mentioned
        r = self.verdict()
        r["tasks"].append({"id": "T-0003", "criteria_met": True, "note": "invented"})
        self.pre_push(head, r)
        self.assertEqual((self.status("T-0001"), self.status("T-0003")), ("done", "review"))

    def test_broken_task_board_never_skips_the_review(self):
        bad = self.repo.path / "docs/tasks/T-0009-bad.md"
        bad.write_bytes(b"---\nid: T-0009\ntitle: caf\xe9\n---\n")  # cp1252, not UTF-8
        head = self.repo.commit({"app.py": "print(8)\n"}, "T-0009 and T-0001")
        self.assertEqual(self.pre_push(head, deep_result(finding("critical"))), (1, 1))  # still reviewed, blocked
        head = self.repo.commit({"docs/b.md": "y\n"}, "T-0009 docs")
        quiet(review.hook_post_commit, head)
        self.assertEqual(self.pre_push(head, deep_result())[0], 0)  # trivial path survives too

    def test_multi_line_note_is_recorded(self):
        head = self.repo.commit({"app.py": "print(9)\n"}, "T-0001")
        r = self.verdict()
        r["tasks"][0]["note"] = "line one\nline two\x00 end"
        self.pre_push(head, r)
        self.assertEqual(self.status("T-0001"), "done")
        self.assertIn("line one line two end", self.tasks.find(self.repo.path, "T-0001").body)

    def test_tasks_can_be_left_alone(self):
        head = self.repo.commit({"app.py": "print(6)\n"}, "T-0001")
        self.pre_push(head, self.verdict(), REVIEW_TASKS="0")
        self.assertEqual(self.status("T-0001"), "review")

    def test_normalize_keeps_only_valid_task_entries(self):
        r = review.normalize_deep({**deep_result(), "tasks": [
            {"id": "T-0001", "criteria_met": "yes", "note": 1}, {"id": "x"}, "junk"]})
        self.assertEqual(r["tasks"], [{"id": "T-0001", "criteria_met": False, "note": "1"}])


class RunAgentParsing(unittest.TestCase):
    """run_agent with a fake CLI: structured_output, text fallback, and errors."""

    def fake_cli(self, payload: dict) -> list[str]:
        script = Path(self.tmp.name) / "fake_claude.py"
        script.write_text(textwrap.dedent(f"""
            import sys, json
            sys.stdin.read()
            print(json.dumps({payload!r}))
        """), encoding="utf-8")
        return [sys.executable, str(script)]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "run.log"

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, payload: dict):
        with mock.patch.object(review, "find_claude", return_value=self.fake_cli(payload)):
            return review.run_agent("triage", "prompt", self.log)

    def test_structured_output(self):
        so = review.triage_result("merge", "low", "ok")
        result, meta = self.call({"is_error": False, "structured_output": so, "total_cost_usd": 0.01,
                                  "usage": {"input_tokens": 3, "output_tokens": 4}})
        self.assertEqual(result, so)
        self.assertEqual((meta["cost"], meta["tokens_out"]), (0.01, 4))

    def test_text_fallback(self):
        so = review.triage_result("merge", "low", "ok")
        result, _ = self.call({"is_error": False, "result": "```json\n" + json.dumps(so) + "\n```"})
        self.assertEqual(result, so)

    def test_error_and_missing_fields_raise(self):
        with self.assertRaises(RuntimeError):
            self.call({"is_error": True, "subtype": "error_max_turns"})
        with self.assertRaises(RuntimeError):
            self.call({"is_error": False, "structured_output": {"decision": "merge"}})


if __name__ == "__main__":
    unittest.main()
