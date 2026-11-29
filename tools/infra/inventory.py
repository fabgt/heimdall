#!/usr/bin/env python3
"""Infrastructure inventory for Heimdall: a compact summary, so agents don't read YAML file by file.

Reports:
  * installed infra tools (helm, kubectl, kubeconform, argocd, ...);
  * Helm charts: version, dependencies, templates, and static checks of the zero-downtime and
    GitOps rules (PDB, probes, preStop, maxUnavailable 0, non-root, no `lookup`, replicas >= 2);
  * Argo CD Application / ApplicationSet manifests;
  * ADRs in docs/adr/ with their status;
  * with --render (needs helm): renders each chart with `helm template`, the way Argo CD does,
    checks the rendered objects, and runs kubeconform when installed.

Usage:
  python tools/infra/inventory.py [--root DIR] [--charts DIR ...] [--render] [--strict]

Exit code: 0, or 1 with --strict when any check FAILs. Stdlib only.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

TOOLS = ["helm", "kubectl", "kubeconform", "argocd", "kustomize", "terraform"]

# (name, required?, regex over all template text of the chart, message when missing/present)
STATIC_CHECKS = [
    ("PodDisruptionBudget", r"kind:\s*PodDisruptionBudget", "UPD-02: no PodDisruptionBudget template"),
    ("maxUnavailable 0", r"maxUnavailable:\s*0\b", "UPD-03: rolling update may drop capacity (maxUnavailable != 0)"),
    ("readiness probe", r"readinessProbe:", "UPD-03: no readinessProbe"),
    ("liveness probe", r"livenessProbe:", "UPD-03: no livenessProbe"),
    ("preStop hook", r"preStop:", "UPD-04: no preStop hook"),
    ("non-root", r"runAsNonRoot:\s*true", "SEC: containers may run as root"),
]
FORBIDDEN = [
    ("no lookup", r"\blookup\s+\"", "GitOps: `lookup` doesn't work under Argo CD (helm template)"),
]


@dataclass
class Check:
    name: str
    status: str  # OK | WARN | FAIL
    detail: str = ""


@dataclass
class Chart:
    path: Path
    name: str = "?"
    version: str = "?"
    app_version: str = "?"
    dependencies: list[str] = field(default_factory=list)
    templates: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers

def scalar(text: str, key: str) -> str | None:
    """Top-level `key: value` from simple YAML (no PyYAML needed for these fields)."""
    m = re.search(rf"^{re.escape(key)}:\s*\"?([^\"#\n]*?)\"?\s*(?:#.*)?$", text, re.M)
    return m.group(1).strip() if m else None


def nested(text: str, parent: str, key: str) -> str | None:
    """`parent:\\n  key: value` from simple YAML."""
    m = re.search(rf"^{re.escape(parent)}:[^\n]*\n((?:[ \t]+[^\n]*\n?)*)", text, re.M)
    return scalar("\n".join(line.strip() for line in m.group(1).splitlines()), key) if m else None


def strip_template_comments(text: str) -> str:
    return re.sub(r"\{\{-?\s*/\*.*?\*/\s*-?\}\}", "", text, flags=re.S)


def as_int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


# ------------------------------------------------------------------------------ charts

def inspect_chart(chart_yaml: Path) -> Chart:
    root = chart_yaml.parent
    meta = chart_yaml.read_text(encoding="utf-8", errors="replace")
    chart = Chart(path=root, name=scalar(meta, "name") or "?", version=scalar(meta, "version") or "?",
                  app_version=scalar(meta, "appVersion") or "?")
    deps = re.search(r"^dependencies:\s*\n((?:[ \t-][^\n]*\n?)*)", meta, re.M)
    if deps:
        chart.dependencies = re.findall(r"-\s*name:\s*\"?([\w.-]+)", deps.group(1))
    tdir = root / "templates"
    files = sorted(p for p in tdir.rglob("*") if p.is_file()) if tdir.is_dir() else []
    chart.templates = [p.relative_to(tdir).as_posix() for p in files]
    text = strip_template_comments("\n".join(p.read_text(encoding="utf-8", errors="replace") for p in files))
    serving = re.search(r"kind:\s*(Deployment|StatefulSet)\b", text) is not None

    if serving:
        for name, pattern, message in STATIC_CHECKS:
            ok = re.search(pattern, text) is not None
            chart.checks.append(Check(name, "OK" if ok else "FAIL", "" if ok else message))
    for name, pattern, message in FORBIDDEN:
        bad = re.search(pattern, text) is not None
        chart.checks.append(Check(name, "FAIL" if bad else "OK", message if bad else ""))

    values_file = root / "values.yaml"
    if serving and values_file.is_file():
        values = values_file.read_text(encoding="utf-8", errors="replace")
        hpa = (nested(values, "autoscaling", "enabled") or "").lower() == "true"
        minimum = as_int(nested(values, "autoscaling", "minReplicas") if hpa else scalar(values, "replicaCount"))
        if minimum is None:
            chart.checks.append(Check("replicas >= 2", "WARN", "replicaCount / autoscaling.minReplicas not found"))
        else:
            chart.checks.append(Check("replicas >= 2", "OK" if minimum >= 2 else "FAIL",
                                      "" if minimum >= 2 else f"UPD-02: default minimum is {minimum}"))
    return chart


def find_charts(dirs: list[Path]) -> list[Chart]:
    seen, charts = set(), []
    for d in dirs:
        if d.is_file() and d.name == "Chart.yaml":
            candidates = [d]
        elif d.is_dir():
            candidates = sorted(d.rglob("Chart.yaml"))
        else:
            candidates = []
        for c in candidates:
            if "charts" in c.parent.parent.parts[-1:]:
                continue  # vendored subchart under <chart>/charts/
            if c.resolve() not in seen:
                seen.add(c.resolve())
                charts.append(inspect_chart(c))
    return charts


# ----------------------------------------------------------------------------- render

def render_checks(chart: Chart) -> list[Check]:
    """helm template (like Argo CD) and checks on the rendered objects."""
    r = subprocess.run(["helm", "template", "inventory", str(chart.path)], capture_output=True, text=True)
    if r.returncode != 0:
        return [Check("helm template", "FAIL", (r.stderr.strip().splitlines() or ["error"])[-1])]
    docs = [d for d in re.split(r"(?m)^---\s*$", r.stdout) if re.search(r"^kind:", d, re.M)]
    kinds = [scalar(d, "kind") for d in docs]
    checks = [Check("helm template", "OK", f"{len(docs)} objects: " + ", ".join(sorted(set(filter(None, kinds)))))]
    has_hpa = "HorizontalPodAutoscaler" in kinds
    for d in docs:
        if scalar(d, "kind") != "Deployment":
            continue
        replicas = as_int(nested(d, "spec", "replicas"))
        if has_hpa and replicas is not None:
            checks.append(Check("HPA owns replicas", "FAIL", "Deployment renders `replicas` although an HPA exists"))
        elif not has_hpa and (replicas or 1) < 2:
            checks.append(Check("replicas >= 2", "FAIL", f"rendered replicas={replicas or 'default 1'}"))
    if shutil.which("kubeconform"):
        k = subprocess.run(["kubeconform", "-strict", "-summary", "-ignore-missing-schemas"],
                           input=r.stdout, capture_output=True, text=True)
        checks.append(Check("kubeconform", "OK" if k.returncode == 0 else "FAIL",
                            (k.stdout.strip().splitlines() or [""])[-1]))
    return checks


# ---------------------------------------------------------------------- argo / adrs

def argo_apps(root: Path) -> list[str]:
    found = []
    for base in (root / "deploy", root / "argocd"):
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.y*ml")):
            if p.parts and "templates" in p.parts:
                continue
            for doc in re.split(r"(?m)^---\s*$", p.read_text(encoding="utf-8", errors="replace")):
                kind = scalar(doc, "kind")
                if kind in ("Application", "ApplicationSet"):
                    name = nested(doc, "metadata", "name") or "?"
                    found.append(f"{kind} `{name}` ({p.relative_to(root).as_posix()})")
    return found


def adrs(root: Path) -> list[str]:
    out = []
    for p in sorted((root / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")):
        if p.name.startswith("0000-"):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        title = re.search(r"^#\s+(.+)$", text, re.M)
        status = re.search(r"\*\*Status:\*\*\s*([^\n]+)", text)
        out.append(f"{p.name}: {title.group(1) if title else '?'} ({status.group(1).strip() if status else 'no status'})")
    return out


# ------------------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    ap.add_argument("--charts", type=Path, nargs="*", help="chart dirs to scan (default: <root>/deploy/helm)")
    ap.add_argument("--render", action="store_true", help="render charts with helm template (needs helm)")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any check FAILs")
    args = ap.parse_args(argv)
    root = args.root.resolve()
    chart_dirs = args.charts or [root / "deploy" / "helm"]

    lines = ["# Infrastructure inventory", ""]
    tools = {t: bool(shutil.which(t)) for t in TOOLS}
    lines.append("**Tools:** " + ", ".join(f"{t} {'yes' if ok else 'no'}" for t, ok in tools.items()))

    charts = find_charts([d if d.is_absolute() else root / d for d in chart_dirs])
    lines += ["", f"## Helm charts ({len(charts)})"]
    if not charts:
        lines.append("None found in: " + ", ".join(str(d) for d in chart_dirs))
    failures = 0
    for c in charts:
        if args.render:
            c.checks += render_checks(c) if tools["helm"] else [Check("helm template", "WARN", "helm not installed")]
        failures += sum(ch.status == "FAIL" for ch in c.checks)
        rel = c.path.relative_to(root).as_posix() if c.path.is_relative_to(root) else str(c.path)
        lines.append(f"- **{c.name}** {c.version} (app {c.app_version}) `{rel}`")
        if c.dependencies:
            lines.append(f"  - dependencies: {', '.join(c.dependencies)}")
        lines.append(f"  - templates: {', '.join(c.templates) or 'none'}")
        bad = [ch for ch in c.checks if ch.status != "OK"]
        ok = [ch.name for ch in c.checks if ch.status == "OK"]
        if ok:
            lines.append(f"  - OK: {', '.join(ok)}")
        for ch in bad:
            lines.append(f"  - {ch.status}: {ch.name}. {ch.detail}")

    apps = argo_apps(root)
    lines += ["", f"## Argo CD ({len(apps)})", *(f"- {a}" for a in apps)] if apps else ["", "## Argo CD (0)", "None found."]
    records = adrs(root)
    lines += ["", f"## ADRs ({len(records)})", *(f"- {r}" for r in records)] if records else ["", "## ADRs (0)", "None yet."]
    lines += ["", f"**Checks failed: {failures}**" + ("" if args.render else " (static only; add --render for rendered checks)")]
    print("\n".join(lines))
    return 1 if (args.strict and failures) else 0


if __name__ == "__main__":
    sys.exit(main())
