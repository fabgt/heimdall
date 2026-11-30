#!/usr/bin/env python3
"""Pre-commit check: no value from a local .env file may appear in staged content.

Reads the repo-root .env plus any other root .env* file that is gitignored, then searches
the staged blob (index content, as bytes) of every added/changed file for each value of
MIN_LEN or more characters. Prints only key names and paths, never values. Modifies nothing.

If Python 3.9+ is missing, the pre-commit wrapper prints a notice and lets the commit through.

Env: SECRETS_CHECK=0 skips the check; a '# secrets-check: ignore' comment (same line after the
value, or the line directly above) excludes one .env key; SECRETS_CHECK_MAX_BYTES (default 1 MiB) caps file size,
bigger files are listed as skipped. Stdlib only.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from pathlib import Path

MIN_LEN = 6
DEFAULT_MAX_BYTES = 1024 * 1024


def git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True)


IGNORE_RE = re.compile(r"^\s*#?\s*secrets-check:\s*ignore\s*$")
IGNORE_LINE_RE = re.compile(r"^\s*#\s*secrets-check:\s*ignore\s*$")


def _add(pairs: list[tuple[str, str]], key: str, value: str) -> None:
    if len(value) >= MIN_LEN:
        pairs.append((key, value))


def parse_env(text: str) -> list[tuple[str, str]]:
    """(KEY, value) pairs for values of MIN_LEN or more chars.

    Handles export, quotes, comments and quoted values that span lines (each line of the
    value is returned as its own pair under the same key). A key is left out when the line
    ends with "# secrets-check: ignore" (after whitespace, or after the closing quote) or the
    line directly above is that comment. The comment is never part of a value; a '#' inside
    quotes, or glued to an unquoted value, belongs to the value.
    """
    lines = [ln.rstrip("\r") for ln in text.lstrip(chr(0xFEFF)).split("\n")]
    pairs: list[tuple[str, str]] = []
    ignore_next = False
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        line = raw.strip()
        above_ignores, ignore_next = ignore_next, bool(IGNORE_LINE_RE.match(line))
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not key or any(c.isspace() for c in key):
            continue
        ignored = above_ignores
        values: list[str]
        quote = value[:1]
        if quote in ("'", '"'):
            body = [value[1:]]
            rest = None
            j = i
            while True:
                pos = body[-1].find(quote)
                if pos >= 0:
                    rest = body[-1][pos + 1 :]
                    body[-1] = body[-1][:pos]
                    break
                if j >= len(lines):
                    break
                body.append(lines[j])
                j += 1
            if rest is None:  # never closed: treat as a single-line value, keep parsing after it
                values = [value[1:].strip()]
            else:
                values = [v.strip() for v in body]
                i = j
                if IGNORE_RE.match(rest) and rest.strip():
                    ignored = True
        else:
            m = re.search(r"\s#", value)
            if m:
                ignored = ignored or bool(IGNORE_RE.match(value[m.start() :].strip()))
                value = value[: m.start()]
            values = [value.strip()]
        if ignored:
            continue
        for v in values:
            _add(pairs, key, v)
    return pairs


def env_files(root: Path) -> list[Path]:
    files = []
    for p in sorted(root.glob(".env*")):
        if not p.is_file():
            continue
        if p.name == ".env" or git("check-ignore", "-q", "--", p.name, cwd=root).returncode == 0:
            files.append(p)
    return files


def staged_blobs(root: Path) -> list[tuple[str, str]]:
    """(path, blob sha) of added/copied/modified/type-changed staged files; submodules excluded."""
    out = git("diff", "--cached", "--raw", "-z", "--no-renames", "--diff-filter=ACMT", cwd=root).stdout
    parts = out.split(b"\0")
    blobs = []
    for meta, path in zip(parts[0::2], parts[1::2]):
        fields = meta.decode().lstrip(":").split()
        if len(fields) >= 4 and fields[1] != "160000":
            blobs.append((path.decode("utf-8", "replace"), fields[3]))
    return blobs


def scan_blobs(root: Path, blobs: list[tuple[str, str]], secrets: list[tuple[str, bytes]], cap: int):
    """Read all blobs through one `git cat-file --batch`; return (hits, skipped paths)."""
    hits: list[tuple[str, str]] = []
    skipped: list[str] = []
    proc = subprocess.Popen(
        ["git", "cat-file", "--batch"], cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )

    def feed() -> None:  # separate thread: avoids a pipe deadlock on large outputs
        try:
            for _, sha in blobs:
                proc.stdin.write(sha.encode() + b"\n")
            proc.stdin.close()
        except OSError:
            pass

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    try:
        for path, _ in blobs:
            header = proc.stdout.readline().split()
            if len(header) != 3 or not header[2].isdigit():
                continue  # "<sha> missing"
            size = int(header[2])
            if size > cap:
                skipped.append(path)
                left = size + 1
                while left > 0:  # discard content and trailing newline in chunks
                    chunk = proc.stdout.read(min(left, 65536))
                    if not chunk:
                        break
                    left -= len(chunk)
                continue
            data = proc.stdout.read(size)
            proc.stdout.read(1)
            for key, value in secrets:
                if value in data:
                    hits.append((key, path))
    finally:
        proc.stdout.close()
        writer.join(timeout=5)
        proc.wait()
    return hits, skipped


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
    blobs = staged_blobs(root)
    if not blobs:
        return 0

    try:
        cap = int(env.get("SECRETS_CHECK_MAX_BYTES", DEFAULT_MAX_BYTES))
    except ValueError:
        cap = DEFAULT_MAX_BYTES
    hits, skipped = scan_blobs(root, blobs, secrets, cap)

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
