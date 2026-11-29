#!/usr/bin/env python3
"""Scaffold a new Heimdall service from the new-service skill templates.

Creates:
  services/<name>/       Python service (FastAPI), Dockerfile, tests
  deploy/helm/<name>/    Helm chart (Deployment, Service, PDB, HPA)

Usage:
  python .claude/skills/new-service/scripts/scaffold.py <name> --description "..." [--dry-run] [--root DIR]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
TEMPLATES = SKILL_DIR / "templates"
REPO_ROOT = SKILL_DIR.parents[2]  # .claude/skills/new-service -> repo root

NAME_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
TARGETS = {
    "service": "services/{name}",
    "chart": "deploy/helm/{name}",
}
SKIP_PARTS = {"__pycache__", ".pytest_cache"}


def render(text: str, values: dict[str, str]) -> str:
    for placeholder, value in values.items():
        text = text.replace(placeholder, value)
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="service name, lowercase-kebab-case (e.g. sensor-ingest)")
    parser.add_argument("--description", required=True, help="one-line description of the service")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root (default: this repo)")
    parser.add_argument("--dry-run", action="store_true", help="list the files without writing them")
    args = parser.parse_args(argv)

    if not NAME_RE.match(args.name) or len(args.name) > 40:
        parser.error("name must be lowercase-kebab-case, start with a letter, max 40 chars")
    if not args.description.strip() or any(c in args.description for c in '"\\\n\r'):
        parser.error("description must be a non-empty single line without quotes or backslashes")

    values = {
        "__SERVICE_NAME__": args.name,
        "__PACKAGE_NAME__": args.name.replace("-", "_"),
        "__DESCRIPTION__": args.description.strip(),
    }

    plan: list[tuple[Path, Path]] = []
    for template_name, target in TARGETS.items():
        dest_root = args.root / target.format(name=args.name)
        if dest_root.exists():
            print(f"error: {dest_root} already exists; refusing to overwrite", file=sys.stderr)
            return 1
        source_root = TEMPLATES / template_name
        for src in sorted(source_root.rglob("*")):
            if src.is_dir() or SKIP_PARTS.intersection(src.parts):
                continue
            rel = Path(render(src.relative_to(source_root).as_posix(), values))
            if rel.suffix == ".tmpl":
                rel = rel.with_suffix("")
            plan.append((src, dest_root / rel))

    for src, dst in plan:
        shown = dst.relative_to(args.root).as_posix()
        if args.dry_run:
            print(f"would create {shown}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(render(src.read_text(encoding="utf-8"), values), encoding="utf-8", newline="\n")
        print(f"created {shown}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
