"""Tests for the new-service scaffold script (stdlib unittest).

Run: python -m unittest discover -s .claude/skills/new-service/tests -v
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import scaffold  # noqa: E402


def scaffold_main(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = scaffold.main(list(args))
        except SystemExit as exc:  # argparse errors
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class ScaffoldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def scaffold(self, name="demo-svc", description="Demo service", *extra):
        return scaffold_main(name, "--description", description, "--root", str(self.root), *extra)

    def test_dry_run_writes_nothing(self):
        code, out, _ = self.scaffold("demo-svc", "Demo service", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would create services/demo-svc/src/demo_svc/main.py", out)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_creates_service_and_chart_with_placeholders_replaced(self):
        code, _, _ = self.scaffold()
        self.assertEqual(code, 0)
        svc, chart = self.root / "services/demo-svc", self.root / "deploy/helm/demo-svc"
        for rel in ("pyproject.toml", "Dockerfile", "src/demo_svc/main.py", "src/demo_svc/__main__.py",
                    "tests/test_health.py"):
            self.assertTrue((svc / rel).is_file(), rel)
        for rel in ("Chart.yaml", "values.yaml", "templates/deployment.yaml", "templates/pdb.yaml"):
            self.assertTrue((chart / rel).is_file(), rel)
        all_files = [p for p in self.root.rglob("*") if p.is_file()]
        self.assertFalse([p for p in all_files if p.suffix == ".tmpl"], "no .tmpl suffix may remain")
        for p in all_files:
            text = p.read_text(encoding="utf-8")
            for placeholder in ("__SERVICE_NAME__", "__PACKAGE_NAME__", "__DESCRIPTION__"):
                self.assertNotIn(placeholder, text, f"{placeholder} left in {p}")
        self.assertIn('description: "Demo service"', (chart / "Chart.yaml").read_text(encoding="utf-8"))
        self.assertIn('"demo_svc.main:app"', (svc / "src/demo_svc/__main__.py").read_text(encoding="utf-8"))

    def test_generated_python_compiles(self):
        self.scaffold()
        for p in (self.root / "services/demo-svc").rglob("*.py"):
            compile(p.read_text(encoding="utf-8"), str(p), "exec")

    def test_chart_is_gitops_safe_and_shutdown_budget_fits(self):
        """Static checks (no helm here): Argo CD renders with `helm template`, so no `lookup`."""
        import re
        self.scaffold()
        chart = self.root / "deploy/helm/demo-svc"
        deployment = (chart / "templates/deployment.yaml").read_text(encoding="utf-8")
        self.assertNotIn("lookup", re.sub(r"\{\{-?\s*/\*.*?\*/\s*-?\}\}", "", deployment, flags=re.S))
        self.assertIn("shutdownMarginSeconds", deployment)
        values = (chart / "values.yaml").read_text(encoding="utf-8")
        num = lambda key: int(re.search(rf"^{key}: (\d+)", values, re.M).group(1))  # noqa: E731
        self.assertLessEqual(num("preStopSleepSeconds") + num("gracefulShutdownSeconds") + num("shutdownMarginSeconds"),
                             num("terminationGracePeriodSeconds"))
        self.assertGreaterEqual(num("shutdownMarginSeconds"), 1)

    def test_refuses_to_overwrite(self):
        self.assertEqual(self.scaffold()[0], 0)
        marker = self.root / "services/demo-svc/README.md"
        marker.write_text("edited", encoding="utf-8")
        code, _, err = self.scaffold()
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertEqual(marker.read_text(encoding="utf-8"), "edited")

    def test_rejects_bad_names_and_descriptions(self):
        for name in ("Bad_Name", "1abc", "a--b", "trailing-", "x" * 41):
            with self.subTest(name=name):
                self.assertEqual(self.scaffold(name)[0], 2)
        for description in ('has "quotes"', "back\\slash", "two\nlines", "   "):
            with self.subTest(description=description):
                self.assertEqual(self.scaffold("ok-name", description)[0], 2)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
