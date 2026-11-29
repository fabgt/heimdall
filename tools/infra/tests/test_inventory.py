"""Tests for tools/infra/inventory.py (stdlib unittest, no helm needed).

Run: python -m unittest discover -s tools/infra/tests -v
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inventory  # noqa: E402

REPO = Path(__file__).resolve().parents[3]

GOOD_DEPLOYMENT = """
apiVersion: apps/v1
kind: Deployment
spec:
  strategy:
    rollingUpdate:
      maxUnavailable: 0
  template:
    spec:
      securityContext:
        runAsNonRoot: true
      containers:
        - readinessProbe: {}
          livenessProbe: {}
          lifecycle:
            preStop: {}
"""


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text), encoding="utf-8")


def run_main(*args: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = inventory.main(list(args))
    return code, out.getvalue()


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def statuses(self, chart_dir: str) -> dict[str, str]:
        (chart,) = inventory.find_charts([self.root / chart_dir])
        return {c.name: c.status for c in chart.checks}

    def test_good_chart_passes(self):
        write(self.root, {
            "deploy/helm/good/Chart.yaml": "name: good\nversion: 1.2.3\nappVersion: \"4.5\"\n",
            "deploy/helm/good/values.yaml": "autoscaling:\n  enabled: true\n  minReplicas: 2\n",
            "deploy/helm/good/templates/deployment.yaml": GOOD_DEPLOYMENT,
            "deploy/helm/good/templates/pdb.yaml": "kind: PodDisruptionBudget\n",
        })
        s = self.statuses("deploy/helm/good")
        self.assertTrue(all(v == "OK" for v in s.values()), s)
        self.assertIn("replicas >= 2", s)

    def test_bad_chart_fails_each_rule(self):
        write(self.root, {
            "deploy/helm/bad/Chart.yaml": "name: bad\nversion: 0.1.0\n",
            "deploy/helm/bad/values.yaml": "replicaCount: 1\nautoscaling:\n  enabled: false\n",
            "deploy/helm/bad/templates/deployment.yaml":
                "kind: Deployment\n{{- if (lookup \"apps/v1\" \"Deployment\" .Release.Namespace \"x\") }}{{ end }}\n",
        })
        s = self.statuses("deploy/helm/bad")
        for name in ("PodDisruptionBudget", "maxUnavailable 0", "readiness probe", "preStop hook",
                     "non-root", "no lookup", "replicas >= 2"):
            self.assertEqual(s[name], "FAIL", name)

    def test_lookup_in_template_comment_is_ignored(self):
        write(self.root, {
            "c/Chart.yaml": "name: c\nversion: 1\n",
            "c/templates/x.yaml": '{{- /* we never use lookup "apps/v1" here */}}\nkind: ConfigMap\n',
        })
        self.assertEqual(self.statuses("c")["no lookup"], "OK")

    def test_non_serving_chart_skips_workload_checks(self):
        write(self.root, {"c/Chart.yaml": "name: c\nversion: 1\n", "c/templates/cm.yaml": "kind: ConfigMap\n"})
        self.assertEqual(set(self.statuses("c")), {"no lookup"})

    def test_dependencies_argo_apps_and_adrs(self):
        write(self.root, {
            "deploy/helm/umbrella/Chart.yaml":
                "name: heimdall\nversion: 0.1.0\ndependencies:\n  - name: sensor-ingest\n    version: 0.1.0\n"
                "  - name: map-service\n    version: 0.1.0\n",
            "deploy/argocd/apps.yaml":
                "apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata:\n  name: heimdall-prod\n---\n"
                "kind: ApplicationSet\nmetadata:\n  name: tenants\n",
            "docs/adr/0000-template.md": "# NNNN. template\n- **Status:** proposed\n",
            "docs/adr/0001-use-nats.md": "# 1. Use NATS JetStream\n\n- **Status:** accepted\n",
        })
        (chart,) = inventory.find_charts([self.root / "deploy/helm"])
        self.assertEqual(chart.dependencies, ["sensor-ingest", "map-service"])
        self.assertEqual(len(inventory.argo_apps(self.root)), 2)
        self.assertEqual(inventory.adrs(self.root), ["0001-use-nats.md: 1. Use NATS JetStream (accepted)"])

    def test_strict_exit_code(self):
        write(self.root, {
            "deploy/helm/bad/Chart.yaml": "name: bad\nversion: 0.1.0\n",
            "deploy/helm/bad/templates/deployment.yaml": "kind: Deployment\n",
        })
        self.assertEqual(run_main("--root", str(self.root))[0], 0)
        code, out = run_main("--root", str(self.root), "--strict")
        self.assertEqual(code, 1)
        self.assertIn("FAIL: PodDisruptionBudget", out)

    def test_new_service_template_chart_passes(self):
        """The chart every new service starts from must pass all static checks."""
        code, out = run_main("--root", str(REPO), "--charts",
                             str(REPO / ".claude/skills/new-service/templates/chart"), "--strict")
        self.assertEqual(code, 0, out)
        self.assertNotIn("FAIL", out)


if __name__ == "__main__":
    unittest.main()
