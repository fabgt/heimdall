"""Tests for tools/ci/ci_check.py (stdlib unittest).

Run: python -m unittest discover -s tools/ci/tests -v
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ci_check  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
SHA = "a" * 40

GOOD_WORKFLOW = f"""
name: pr
on:
  pull_request:
    branches: [main]
permissions:
  contents: read
jobs:
  unit:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@{SHA} # v4
      - name: gate:unit
        run: python -m unittest discover -s tools/tasks/tests
"""

POST_MERGE = f"""
name: main
on:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  integration:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@{SHA}
      - name: gate:integration
        run: make integration
"""

JENKINSFILE = """
pipeline {
  agent any
  options { timeout(time: 30, unit: 'MINUTES') }
  stages {
    stage('gate:sil') {
      when { branch 'main' }
      steps { sh 'make sil' }
    }
  }
}
"""


class CiCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text), encoding="utf-8")

    def gates(self, *gates: dict) -> None:
        self.write("docs/testing/gates.json", json.dumps({"gates": list(gates)}))

    def check(self) -> ci_check.Report:
        with mock.patch.object(ci_check.shutil, "which", return_value=None):  # no actionlint in tests
            return ci_check.run_checks(self.root)[0]

    def run_main(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(ci_check.shutil, "which", return_value=None):
            code = ci_check.main(["--root", str(self.root), *args])
        return code, out.getvalue()

    def test_empty_repository_is_ok_with_notes(self):
        rep = self.check()
        self.assertEqual(rep.errors, [])
        self.assertTrue(any("no pipelines yet" in n for n in rep.notes))
        self.assertTrue(any("gates.json not written yet" in n for n in rep.notes))

    def test_good_pipelines_and_wired_gates_pass(self):
        self.write(".github/workflows/pr.yml", GOOD_WORKFLOW)
        self.write(".github/workflows/main.yml", POST_MERGE)
        self.write("Jenkinsfile", JENKINSFILE)
        self.gates({"id": "unit", "stage": "pre-merge", "command": "python -m unittest", "required": True},
                   {"id": "integration", "stage": "post-merge", "command": "make integration", "required": True},
                   {"id": "sil", "stage": "post-merge", "command": "make sil", "required": True})
        rep = self.check()
        self.assertEqual((rep.errors, rep.warnings), ([], []))
        code, out = self.run_main("gates")
        self.assertEqual(code, 0)
        self.assertIn("integration", out)
        self.assertIn(".github/workflows/main.yml", out)
        self.assertIn("Jenkinsfile", out)

    def test_stage_detection(self):
        self.assertEqual(ci_check.github_stages("on:\n  pull_request:\n"), {"pre-merge"})
        self.assertEqual(ci_check.github_stages("on:\n  push:\n    branches: [main]\n"), {"post-merge"})
        self.assertEqual(ci_check.github_stages("on:\n  push:\n    tags: ['v*']\n"), {"release"})
        self.assertEqual(ci_check.github_stages("on:\n  schedule:\n    - cron: '0 2 * * *'\n"), {"nightly"})
        self.assertEqual(ci_check.github_stages("on: [push, pull_request]\n"), {"pre-merge", "post-merge"})
        self.assertEqual(ci_check.jenkins_stages("when { changeRequest() }"), {"pre-merge"})
        self.assertEqual(ci_check.jenkins_stages("steps { sh 'x' }"), set(ci_check.STAGES))

    def test_github_hygiene_errors(self):
        self.write(".github/workflows/bad.yml", """
            on: pull_request_target
            jobs:
              a:
                runs-on: ubuntu-latest
                steps:
                  - uses: actions/checkout@v4
                  - uses: ./local-action
                  - run: echo AKIAABCDEFGHIJKLMNOP
            """)
        errors = "\n".join(self.check().errors)
        for fragment in ("no top-level `permissions:`", "1 job(s) without `timeout-minutes:`",
                         "`actions/checkout@v4` is not pinned", "`pull_request_target` runs untrusted code",
                         "AWS access key"):
            self.assertIn(fragment, errors)
        self.assertNotIn("./local-action", errors)  # local actions need no pin

    def test_pull_request_target_can_be_justified(self):
        self.write(".github/workflows/label.yml", GOOD_WORKFLOW.replace(
            "  pull_request:", "  pull_request_target:  # ci-check: allow pull_request_target labels only, no checkout"))
        self.assertFalse(any("pull_request_target" in e for e in self.check().errors))

    def test_jenkins_hygiene_errors(self):
        self.write("Jenkinsfile", "node { sh 'make' }\n")
        errors = "\n".join(self.check().errors)
        self.assertIn("not a declarative", errors)
        self.assertIn("no `timeout(...)`", errors)

    def test_required_gate_not_wired_fails_and_optional_warns(self):
        self.write(".github/workflows/pr.yml", GOOD_WORKFLOW)
        self.gates({"id": "unit", "stage": "post-merge", "command": "python -m unittest", "required": True},
                   {"id": "e2e", "stage": "nightly", "command": "make e2e", "required": False})
        rep = self.check()
        self.assertTrue(any("gate unit (post-merge) is wired only in .github/workflows/pr.yml" in e for e in rep.errors))
        self.assertTrue(any("gate e2e (nightly) is not wired" in w for w in rep.warnings))
        self.assertEqual(self.run_main()[0], 1)

    def test_unknown_gate_in_pipeline_warns(self):
        self.write(".github/workflows/pr.yml", GOOD_WORKFLOW)
        self.gates()
        rep = self.check()
        self.assertTrue(any("`gate:unit` is not in docs/testing/gates.json" in w for w in rep.warnings))
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.run_main("--strict")[0], 1)

    def test_invalid_gates_file(self):
        self.gates({"id": "Bad Id", "stage": "x"}, {"id": "ok", "stage": "weekly", "command": "", "required": "yes"},
                   {"id": "dup", "stage": "nightly", "command": "x", "required": True},
                   {"id": "dup", "stage": "nightly", "command": "x", "required": True})
        errors = "\n".join(self.check().errors)
        for fragment in ("id must be lowercase", "stage must be one of", "duplicate id dup"):
            self.assertIn(fragment, errors)

    def test_actionlint_runs_when_installed(self):
        self.write(".github/workflows/pr.yml", GOOD_WORKFLOW)
        with mock.patch.object(ci_check.shutil, "which", return_value="actionlint"), \
                mock.patch.object(ci_check.subprocess, "run",
                                  return_value=mock.Mock(returncode=1, stdout="pr.yml:3:1: bad", stderr="")):
            rep = ci_check.run_checks(self.root)[0]
        self.assertIn("actionlint: pr.yml:3:1: bad", rep.errors)

    def test_live_ci_deny_rules(self):
        """.claude/settings.json lets agents trigger and inspect CI, never touch secrets, settings or job configs."""
        import re
        deny = json.loads((REPO / ".claude/settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]

        def denied(tool: str, command: str) -> bool:
            for rule in deny:
                m = re.fullmatch(rf"{tool}\((.*)\)", rule)
                if m and re.fullmatch(".*".join(map(re.escape, m.group(1).split("*"))), command, re.S):
                    return True
            return False
        blocked = ["gh secret set DB_PASSWORD", "gh -R fabgt/heimdall secret list", "gh variable set X --body y",
                   "gh workflow disable ci.yml", "gh workflow enable ci.yml", "gh run delete 123",
                   "gh cache delete --all", "gh repo edit --default-branch dev", "gh ruleset list",
                   "gh api repos/fabgt/heimdall/branches/main/protection -X PUT --input p.json",
                   "gh api repos/x/y --method PATCH -f private=true",
                   "java -jar jenkins-cli.jar -s http://ci create-job build < job.xml",
                   "java -jar jenkins-cli.jar -s http://ci delete-credentials system::system::jenkins _ id",
                   "java -jar jenkins-cli.jar groovy = < script.groovy"]
        allowed = ["gh workflow run ci.yml --ref main", "gh run rerun 123 --failed", "gh run list --limit 5",
                   "gh run view 123 --log-failed", "gh workflow list", "gh api repos/fabgt/heimdall/actions/runs",
                   "java -jar jenkins-cli.jar -s http://ci build heimdall/main -f", "actionlint",
                   "python tools/ci/ci_check.py"]
        for tool in ("Bash", "PowerShell"):
            for command in blocked:
                with self.subTest(tool=tool, command=command):
                    self.assertTrue(denied(tool, command))
            for command in allowed:
                with self.subTest(tool=tool, command=command):
                    self.assertFalse(denied(tool, command))

    def test_repository_passes(self):
        """The real repository's pipelines and gates must always pass."""
        with mock.patch.object(ci_check.shutil, "which", return_value=None):
            rep = ci_check.run_checks(REPO)[0]
        self.assertEqual(rep.errors, [])


if __name__ == "__main__":
    unittest.main()
