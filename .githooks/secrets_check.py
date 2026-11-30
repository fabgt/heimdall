#!/usr/bin/env python3
"""Pre-commit check: no value from a local .env file may appear in staged content.

Reads the repo-root .env plus any other root .env* file that is gitignored, then searches
the staged blob (index content, as bytes) of every added/changed file for each value of
MIN_LEN or more characters. Prints only key names and paths, never values. Modifies nothing.

If Python 3.9+ is missing, the pre-commit wrapper prints a notice and lets the commit through.

Env: SECRETS_CHECK=0 skips the check; SECRETS_CHECK_MAX_BYTES (default 1 MiB) caps file size,
bigger files are listed as skipped. Stdlib only.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

MIN_LEN = 6
DEFAULT_MAX_BYTES = 1024 * 1024


def git(*args: str, input: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], input=input, capture_output=True)


def parse_env(text: str) -> list[tuple[str, str]]:
    """KEY=value pairs with value >= MIN_LEN chars. Handles export, quotes, comments."""
    pairs = []
    for line in text.lstrip(chr(0xFEFF)).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not key or any(c.isspace() for c in key):
            continue
        if value[:1] in ("'", '"') and value.count(value[0]) >= 2:
            value = value[1 : value.index(value[0], 1)]
        else:
            value = value.split(" #", 1)[0].strip()
        if len(value) >= MIN_LEN:
            pairs.append((key, value))
    return pairs


def env_files(root: Path) -> list[Path]:
    files = []
    for p in sorted(root.glob(".env*")):
        if not p.is_file():
            continue
        if p.name == ".env" or git("check-ignore", "-q", "--", p.name).returncode == 0:
            files.append(p)
    return files


def staged_blobs() -> list[tuple[str, str]]:
    """(path, blob sha) of added/copied/modified staged files; submodules excluded."""
    out = git("diff", "--cached", "--raw", "-z", "--no-renames", "--diff-filter=ACM").stdout
    parts = out.split(b"\0")
    blobs = []
    for meta, path in zip(parts[0::2], parts[1::2]):
        fields = meta.decode().lstrip(":").split()
        if len(fields) >= 4 and fields[1] != "160000":
            blobs.append((path.decode("utf-8", "replace"), fields[3]))
    return blobs


def main(env: dict | None = None) -> int:
    env = os.environ if env is None else env
    if hasattr(sys.stderr, "reconfigure"):  # readable non-ASCII paths on the Windows console
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    if env.get("SECRETS_CHECK", "1") == "0":
        return 0
    top = git("rev-parse", "--show-toplevel")
    if top.returncode != 0:
        return 0
    root = Path(top.stdout.decode().strip())

    secrets: list[tuple[str, bytes]] = []
    for f in env_files(root):
        try:
            text = f.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        secrets += [(k, v.encode("utf-8")) for k, v in parse_env(text)]
    if not secrets:
        return 0
    blobs = staged_blobs()
    if not blobs:
        return 0

    try:
        cap = int(env.get("SECRETS_CHECK_MAX_BYTES", DEFAULT_MAX_BYTES))
    except ValueError:
        cap = DEFAULT_MAX_BYTES
    hits: list[tuple[str, str]] = []
    skipped: list[str] = []
    for path, sha in blobs:
        size = git("cat-file", "-s", sha).stdout.strip()
        if not size.isdigit():
            continue
        if int(size) > cap:
            skipped.append(path)
            continue
        data = git("cat-file", "blob", sha).stdout
        for key, value in secrets:
            if value in data:
                hits.append((key, path))

    if skipped:
        print(f"secrets-check: skipped (larger than {cap} bytes): {', '.join(skipped)}", file=sys.stderr)
    if hits:
        print("secrets-check: commit blocked, staged content contains a value from a local .env file:", file=sys.stderr)
        for key, path in sorted(set(hits)):
            print(f"  {key} in {path}", file=sys.stderr)
        print("Unstage or remove it. If it is a false positive: SECRETS_CHECK=0 git commit ...", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
