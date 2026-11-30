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
        def stages(text: str) -> set:
            return ci_check.github_stages(ci_check.github_triggers(text))
        self.assertEqual(stages("on:\n  pull_request:\n"), {"pre-merge"})
        self.assertEqual(stages("on:\n  push:\n    branches: [main]\n"), {"post-merge"})
        self.assertEqual(stages("on:\n  push:\n    tags: ['v*']\n"), {"release"})
        self.assertEqual(stages("on:\n  schedule:\n    - cron: '0 2 * * *'\n"), {"nightly"})
        self.assertEqual(stages("on: [push, pull_request]\n"), {"pre-merge", "post-merge"})
        self.assertEqual(stages("on:\n  release:\n    types: [published]\n"), {"release"})
        # release *branches* are not releases, and tags-ignore is not a tag filter
        self.assertEqual(stages("on:\n  push:\n    branches: [main, 'release/**']\n"), {"post-merge"})
        self.assertEqual(stages("on:\n  push:\n    tags-ignore: ['v*']\n"), {"post-merge"})
        self.assertEqual(stages("on:\n  workflow_call:\n"), set())
        # only main counts: pull requests to a release branch or pushes to develop are not the main stages
        self.assertEqual(stages("on:\n  pull_request:\n    branches: [release/1.x]\n"), set())
        self.assertEqual(stages("on:\n  push:\n    branches: [develop]\n"), set())
        self.assertEqual(stages("on:\n  push:\n    branches-ignore: [main]\n"), set())
        self.assertEqual(stages("on:\n  push:\n    branches: ['**', '!main']\n"), set())
        self.assertEqual(stages("on:\n  push:\n    branches:\n      - 'release/**'\n      - main\n"), {"post-merge"})
        self.assertEqual(stages("on:\n  pull_request:\n    branches: ['ma*']\n"), {"pre-merge"})
        self.assertEqual(stages("on:\n  push:\n    branches: [develop]\n    tags: ['v*']\n"), {"release"})
        self.assertEqual(ci_check.github_triggers("on: {push: {branches: [main]}}\n"),
                         {ci_check.FLOW: "{push: {branches: [main]}}"})

    def test_github_gates_in_comments_or_under_if_are_not_wired(self):
        self.write(".github/workflows/main.yml", f"""
            on:
              push:
                branches: [main]
            permissions:
              contents: read
            jobs:
              it:
                runs-on: ubuntu-latest
                timeout-minutes: 30
                steps:
                  # - name: gate:old
                  - name: gate:it
                    run: make it
                  - name: gate:docs
                    if: github.actor != 'bot'
                    run: make docs
              nightly-ish:
                if: github.event.head_commit.message != 'skip'
                runs-on: ubuntu-latest
                timeout-minutes: 30
                name: gate:e2e
                steps:
                  - run: make e2e
            """)
        self.gates(*({"id": g, "stage": "post-merge", "command": "make", "required": True}
                     for g in ("it", "old", "docs", "e2e")))
        rep = self.check()
        errors = "\n".join(rep.errors)
        self.assertNotIn("gate it ", errors)
        self.assertIn("gate old (post-merge) is not wired", errors)
        self.assertIn("gate docs (post-merge) is wired only in .github/workflows/main.yml", errors)
        self.assertIn("gate e2e (post-merge) is wired only in .github/workflows/main.yml", errors)
        self.assertEqual(sum("with an `if:`" in w for w in rep.warnings), 2, rep.warnings)

    def test_flow_style_on_and_permissions(self):
        self.write(".github/workflows/flow.yml", f"""
            on: {{push: {{branches: [main]}}}}
            permissions: {{ contents: write }}
            jobs:
              it:
                runs-on: ubuntu-latest
                timeout-minutes: 5
                steps:
                  - name: gate:it
                    run: make it
            """)
        self.gates({"id": "it", "stage": "post-merge", "command": "make it", "required": True})
        rep = self.check()
        self.assertTrue(any("top-level write scope (contents: write)" in e for e in rep.errors), rep.errors)
        self.assertTrue(any("gate it (post-merge)" in e for e in rep.errors), rep.errors)
        self.assertTrue(any("flow-style `on:" in e for e in rep.errors), rep.errors)
        # a flow-style pull_request_target can't slip through as a warning
        self.write(".github/workflows/flow.yml", "on: {pull_request_target: {branches: [main]}}\n"
                   "permissions: {contents: read}\njobs: {}\n")
        self.assertTrue(any("flow.yml: flow-style" in e for e in self.check().errors))

    def test_partial_triggers_needs_and_conditional_calls(self):
        self.write(".github/workflows/pr.yml", f"""
            on:
              pull_request:
                paths: ['services/**']
              push:
                branches: [main]
            permissions:
              contents: read
            jobs:
              guard:
                if: github.actor != 'bot'
                runs-on: ubuntu-latest
                timeout-minutes: 5
                steps:
                  - run: true
              it:
                needs: guard
                runs-on: ubuntu-latest
                timeout-minutes: 30
                steps:
                  - name: gate:it
                    run: make it
              unit:
                runs-on: ubuntu-latest
                timeout-minutes: 30
                steps:
                  - name: gate:unit
                    run: make unit
              call:
                if: github.event_name == 'push'
                uses: ./.github/workflows/lib.yml
            """)
        self.write(".github/workflows/lib.yml", f"""
            on: workflow_call
            permissions:
              contents: read
            jobs:
              lib:
                runs-on: ubuntu-latest
                timeout-minutes: 30
                steps:
                  - name: gate:lib
                    run: make lib
            """)
        self.gates({"id": "unit", "stage": "pre-merge", "command": "make unit", "required": True},
                   {"id": "it", "stage": "post-merge", "command": "make it", "required": True},
                   {"id": "lib", "stage": "post-merge", "command": "make lib", "required": True})
        rep = self.check()
        errors = "\n".join(rep.errors)
        self.assertIn("gate unit (pre-merge) is wired only in", errors)   # paths filter: not every PR
        self.assertIn("gate it (post-merge) is wired only in", errors)    # needs a job with an if
        self.assertIn("gate lib (post-merge) is wired only in", errors)   # called from a job with an if
        self.assertTrue(any("`pull_request` has a paths filter" in w for w in rep.warnings), rep.warnings)
        self.assertTrue(any("job `call` calls lib.yml under an `if:`" in w for w in rep.warnings), rep.warnings)
        self.assertEqual(ci_check.github_stages({"push": "tags: ['v*']\npaths: ['src/**']"}), {"release"})
        self.assertEqual(ci_check.github_stages({"pull_request": "types: [closed]"}), set())
        self.assertEqual(ci_check.github_stages({"pull_request": "types: [opened, synchronize, labeled]"}),
                         {"pre-merge"})

    def test_jenkins_stages_per_gate(self):
        text = """
            pipeline {
              agent any
              options { timeout(time: 30, unit: 'MINUTES') }
              stages {
                stage('gate:unit') { when { changeRequest() } steps { sh 'make unit' } }
                stage('gate:it') { when { branch 'main' } steps { sh 'make it' } }
                stage('publish') { when { branch 'main' } steps { sh 'docker tag a b' } }
                stage('gate:release') { when { buildingTag() } steps { sh 'make release' } }
                stage('gate:lint') { steps { sh 'make lint' } }
              }
            }
            """
        got = ci_check.jenkins_gate_stages(textwrap.dedent(text))
        self.assertEqual(got["unit"], {"pre-merge"})        # not post-merge, although another stage is
        self.assertEqual(got["it"], {"post-merge"})         # `docker tag` elsewhere doesn't make it a release
        self.assertEqual(got["release"], {"release"})
        self.assertEqual(got["lint"], {"pre-merge", "post-merge", "release"})  # no cron trigger: not nightly
        self.assertIn("nightly", ci_check.jenkins_gate_stages(
            "pipeline { triggers { cron('H 2 * * *') } stages { stage('gate:x') { steps { sh 'x' } } } }")["x"])

    def test_jenkins_unreadable_when_is_not_counted_as_wired(self):
        self.write("Jenkinsfile", """
            pipeline {
              agent any
              options { timeout(time: 30, unit: 'MINUTES') }
              stages {
                stage('gate:it') { when { branch 'develop' } steps { sh 'make it' } }
                stage('gate:pr') { when { not { changeRequest() } } steps { sh 'make pr' } }
              }
            }
            """)
        self.gates({"id": "it", "stage": "post-merge", "command": "make it", "required": True},
                   {"id": "pr", "stage": "pre-merge", "command": "make pr", "required": True})
        rep = self.check()
        self.assertTrue(any("gate it (post-merge) is wired only in Jenkinsfile" in e for e in rep.errors), rep.errors)
        self.assertTrue(any("gate pr (pre-merge) is wired only in Jenkinsfile" in e for e in rep.errors), rep.errors)
        self.assertEqual(sum("can't read" in w for w in rep.warnings), 2)

    def test_jenkins_comments_several_conditions_and_parent_when(self):
        text = textwrap.dedent("""
            pipeline {
              agent any
              options { timeout(time: 30, unit: 'MINUTES') }
              stages {
                // stage('gate:old') { steps { sh 'make old' } }
                /* stage('gate:older') { steps { sh 'make older' } } */
                stage('gate:both') { when { branch 'main'; changeRequest() } steps { sh 'make both' } }
                stage('gate:pr') { when { beforeAgent true; changeRequest(target: 'main') } steps { sh 'x' } }
                stage('checks') {
                  when { branch 'develop' }
                  parallel {
                    stage('gate:nested') { steps { sh 'make nested' } }
                  }
                }
                stage('group') {
                  stages { stage('gate:inner') { when { branch 'main' } steps { sh 'curl http://x/y' } } }
                }
              }
            }
            """)
        unclear = []
        got = ci_check.jenkins_gate_stages(text, unclear)
        self.assertNotIn("old", got)
        self.assertNotIn("older", got)
        self.assertEqual(got["both"], set())          # both conditions must hold: never a plain stage
        self.assertEqual(got["pr"], {"pre-merge"})
        self.assertEqual(got["nested"], set())        # the parent stage's when decides
        self.assertEqual(got["inner"], {"post-merge"})
        self.assertEqual(sorted(unclear), ["both", "nested"])

    def test_groovy_library_files_are_scanned_for_secrets(self):
        self.write("jenkins/vars/deploy.groovy", "def call() { sh 'echo AKIAABCDEFGHIJKLMNOP' }\n")
        self.assertTrue(any("deploy.groovy: looks like a AWS access key" in e for e in self.check().errors))

    def test_reusable_workflows_inherit_the_callers_stages(self):
        self.write(".github/workflows/tests.yml", f"""
            on:
              workflow_call:
            permissions:
              contents: read
            jobs:
              unit:
                runs-on: ubuntu-latest
                timeout-minutes: 10
                steps:
                  - uses: actions/checkout@{SHA}
                  - name: gate:unit
                    run: make unit
            """)
        self.write(".github/workflows/pr.yml", """
            on:
              pull_request:
            permissions:
              contents: read
            jobs:
              tests:
                uses: ./.github/workflows/tests.yml
            """)
        self.gates({"id": "unit", "stage": "pre-merge", "command": "make unit", "required": True})
        rep = self.check()
        self.assertEqual((rep.errors, rep.warnings), ([], []))  # wired via the caller; no "runs by hand" warning

    def test_least_privilege_and_job_timeouts(self):
        self.write(".github/workflows/a.yml", f"""
            on: push
            permissions: write-all
            jobs:
              one:
                runs-on: ubuntu-latest
                steps:
                  - uses: actions/checkout@{SHA}
                    timeout-minutes: 5
                  - run: make
                    timeout-minutes: 5
              two:
                runs-on: ubuntu-latest
                timeout-minutes: 10
                steps:
                  - run: make
            """)
        self.write(".github/workflows/b.yml", """
            on: push
            permissions:
              contents: write
            jobs: {}
            """)
        self.write(".github/workflows/c.yml", """
            on: push
            # ci-check: allow write publishes the changelog to the repo
            permissions:
              contents: write
            jobs: {}
            """)
        errors = "\n".join(self.check().errors)
        self.assertIn("a.yml: `permissions: write-all`", errors)
        self.assertIn("a.yml: job `one` has no job-level `timeout-minutes:`", errors)  # step timeouts don't count
        self.assertNotIn("job `two`", errors)
        self.assertIn("b.yml: top-level write scope (contents: write)", errors)
        self.assertNotIn("c.yml", errors)

    def test_compact_steps_are_not_mistaken_for_a_reusable_call(self):
        self.write(".github/workflows/compact.yml", f"""
            on: pull_request
            permissions:
              contents: read
            jobs:
              build:
                runs-on: ubuntu-latest
                steps:
                - uses: actions/checkout@{SHA}
                - run: make
            """)
        self.assertTrue(any("job `build` has no job-level `timeout-minutes:`" in e for e in self.check().errors))

    def test_github_hygiene_errors(self):
        self.write(".github/workflows/bad.yml", """
            on: pull_request_target
            jobs:
              a:
                runs-on: ubuntu-latest
                steps:
                  - uses: actions/checkout@v4
                  - uses: ./local-action
                  - run: echo AKIAABCDEFGHIJKLMNOP github_pat_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            """)
        errors = "\n".join(self.check().errors)
        for fragment in ("no top-level `permissions:`", "job `a` has no job-level `timeout-minutes:`",
                         "`actions/checkout@v4` is not pinned", "`pull_request_target` runs untrusted code",
                         "AWS access key", "fine-grained token"):
            self.assertIn(fragment, errors)
        self.assertNotIn("./local-action", errors)  # local actions need no pin

    def test_pull_request_target_can_be_justified(self):
        self.write(".github/workflows/label.yml", GOOD_WORKFLOW.replace(
            "  pull_request:", "  pull_request_target:  # ci-check: allow pull_request_target labels only, no checkout"))
        self.assertFalse(any("pull_request_target" in e for e in self.check().errors))
        self.write(".github/workflows/label.yml", GOOD_WORKFLOW.replace(
            "  pull_request:", "  pull_request_target:  # ci-check: allow pull_request_target"))
        self.assertTrue(any("pull_request_target" in e for e in self.check().errors))  # a reason is required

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
        with mock.patch.object(ci_check.shutil, "which", return_value="actionlint"), \
                mock.patch.object(ci_check.subprocess, "run",
                                  side_effect=ci_check.subprocess.TimeoutExpired("actionlint", 120)):
            rep = ci_check.run_checks(self.root)[0]
        self.assertTrue(any(e.startswith("actionlint could not run") for e in rep.errors))

    def test_lists_at_the_keys_own_indent(self):
        text = textwrap.dedent("""
            on:
              push:
                branches:
                - main
            jobs:
              guard:
                if: github.actor != 'bot'
                steps:
                - run: true
              it:
                needs:
                - guard
                steps:
                - name: gate:it
                  run: make it
              docs:
                steps:
                - name: gate:docs
                  if: always()
                  run: make docs
                - name: gate:unit
                  run: make unit
            """)
        self.assertEqual(ci_check.github_stages(ci_check.github_triggers(text)), {"post-merge"})
        self.assertEqual(ci_check.github_gates(text), ({"unit"}, {"it", "docs"}))

    def test_groovy_strings_are_not_comments(self):
        text = textwrap.dedent("""
            pipeline {
              agent any
              options { timeout(time: 30, unit: 'MINUTES') }
              stages {
                stage('clean') { steps { sh 'rm -rf dist/*' } }
                stage('checks') {
                  when { branch 'develop' }
                  stages { stage('gate:it') { steps { sh 'make it' } } }
                }
                stage('lint') { steps { sh 'eslint "src/**/*.js"'; sh "curl http://x/y" } }
              }
            }
            """)
        unclear = []
        self.assertEqual(ci_check.jenkins_gate_stages(text, unclear), {"it": set()})
        self.assertEqual(unclear, ["it"])
        self.assertIn("timeout(", ci_check.strip_groovy_comments(text))

    def test_gates_command_reports_a_broken_gates_file(self):
        self.write("docs/testing/gates.json", "{not json")
        code, out = self.run_main("gates")
        self.assertEqual(code, 1)
        self.assertIn("invalid JSON", out)
        self.assertNotIn("no gates defined", out)

    def test_deny_rules_are_generated(self):
        sys.path.insert(0, str(REPO / "tools" / "ci"))
        import deny_rules
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(deny_rules.main([]), 0, "run: python tools/ci/deny_rules.py --write")
        generated = deny_rules.rules()
        hand = ["Bash(kubectl apply *)", "Bash(gh auth token*)", "Bash(*curl*old-rule*)"]
        merged = deny_rules.merged([generated[5], *hand, generated[0]])
        self.assertEqual(merged, hand + generated)  # never drops a rule it didn't generate

    def test_live_ci_deny_rules(self):
        """.claude/settings.json lets agents trigger and inspect CI, never touch secrets, settings or job configs."""
        import re
        deny = json.loads((REPO / ".claude/settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]

        def denied(tool: str, command: str) -> bool:
            # checked live (2026-11-30): PowerShell rules ignore case, Bash rules don't
            flags = re.S | (re.I if tool == "PowerShell" else 0)
            for rule in deny:
                m = re.fullmatch(rf"{tool}\((.*)\)", rule)
                if m and re.fullmatch(".*".join(map(re.escape, m.group(1).split("*"))), command, flags):
                    return True
            return False
        blocked = ["gh secret set DB_PASSWORD", "gh -R fabgt/heimdall secret list", "gh variable set X --body y",
                   "gh workflow disable ci.yml", "gh workflow enable ci.yml", "gh run delete 123",
                   "gh cache delete --all", "gh repo edit --default-branch dev", "gh ruleset list",
                   "gh api repos/fabgt/heimdall/branches/main/protection -X PUT --input p.json",
                   "gh api repos/x/y --method PATCH -f private=true",
                   "gh api repos/o/r/rulesets --input r.json", "gh api graphql -f query='mutation { x }'",
                   "gh api repos/o/r -XPATCH", "gh api repos/o/r --method=DELETE",
                   "gh api repos/o/r/hooks -F url=https://x", "gh api repos/o/r/hooks --raw-field a=b",
                   "gh api -X DELETE repos/o/r/rulesets/1", "gh api -f private=true repos/o/r",
                   "gh api --method PUT repos/o/r/branches/main/protection",
                   "curl -X PATCH -d '{}' https://api.github.com/repos/o/r",
                   "curl -H 'Authorization: token x' --data '{}' https://api.github.com/repos/o/r/hooks",
                   "Invoke-WebRequest -Method Patch -Uri https://api.github.com/repos/o/r",
                   "wget --method=DELETE https://api.github.com/repos/o/r",
                   "wget --post-data '{}' https://api.github.com/repos/o/r/hooks",
                   "java -jar jenkins-cli.jar -s http://ci disable-job heimdall",
                   "java -jar jenkins-cli.jar -s http://ci safe-shutdown",
                   "java -jar jenkins-cli.jar -s http://ci delete-node agent-1",
                   "curl -X POST http://ci/scriptText --data-urlencode script=x",
                   "curl -X POST http://ci/job/x/config.xml --data-binary @c.xml",
                   "Invoke-WebRequest -Method Post http://ci/createItem?name=x",
                   "java -jar jenkins-cli.jar -s http://ci create-job build < job.xml",
                   "java -jar jenkins-cli.jar -s http://ci delete-credentials system::system::jenkins _ id",
                   "java -jar jenkins-cli.jar groovy = < script.groovy",
                   # every curl/wget/web-cmdlet call to the GitHub API, whatever the write flag
                   "curl --request PATCH https://api.github.com/repos/o/r",
                   "curl --json '{}' https://api.github.com/repos/o/r/hooks",
                   "curl -F file=@a.zip https://uploads.github.com/repos/o/r/releases/1/assets",
                   "curl -T a.zip https://uploads.github.com/repos/o/r/releases/1/assets",
                   "curl -s https://api.github.com/repos/fabgt/heimdall/actions/runs",
                   "CURL -X POST https://api.github.com/repos/o/r/dispatches",
                   "invoke-restmethod -Method Put https://api.github.com/repos/o/r/actions/permissions",
                   # Jenkins write endpoints
                   "curl -X POST http://ci/safeRestart", "curl --request POST http://ci/quietDown",
                   "curl -X POST http://ci/exit", "curl -X POST http://ci/job/heimdall/disable",
                   "curl -X POST http://ci/job/heimdall/configSubmit --data-binary @c",
                   "curl --json '{}' http://ci/pluginManager/installNecessaryPlugins",
                   "curl -X POST http://ci/credentials/store/system/domain/_/createCredentials",
                   "wget --post-data x http://ci/computer/agent-1/toggleOffline",
                   # repository, releases, admin merges and variables
                   "gh repo delete fabgt/heimdall --yes", "gh repo archive fabgt/heimdall",
                   "gh repo rename heimdall2", "gh -R fabgt/heimdall release create v1.0.0",
                   "gh release delete v1.0.0", "gh release upload v1 a.zip", "gh pr merge 12 --admin",
                   "gh pr merge --admin 12", "gh api repos/o/r/actions/variables",
                   "gh api repos/o/r/environments/prod/variables", "gh api repos/o/r/actions/secrets"]
        allowed = ["gh workflow run ci.yml --ref main", "gh run rerun 123 --failed", "gh run list --limit 5",
                   "gh run view 123 --log-failed", "gh workflow list", "gh api repos/fabgt/heimdall/actions/runs",
                   "gh api repos/fabgt/heimdall/actions/runs --paginate --jq '.workflow_runs[].status'",
                   "gh api repos/fabgt/heimdall-forks/pulls -H 'Accept: application/vnd.github+json'",
                   "curl -s http://ci/job/heimdall/lastBuild/api/json",
                   "curl -s http://ci/job/heimdall/build -X POST",  # triggering runs is allowed
                   "gh pr merge 12 --squash", "gh release list", "gh release view v1.0.0", "gh repo view",
                   "curl -s http://localhost:8000/healthz",
                   'git commit -m "deny gh api -X writes"',  # gh rules match only at the start of a command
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
