"""Configuration (.env loading, CLI) and credential redaction."""
from __future__ import annotations

import argparse
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = REPO_ROOT / ".env"
DEFAULT_PORT = 8080
STREAMS = ("stream1", "stream2")
KEYS = ("TAPO_HOST", "TAPO_USER", "TAPO_PASSWORD")
ALIASES = {"TAPO_HOST": "TAPO_CAM_IP", "TAPO_USER": "TAPO_CAM_USER", "TAPO_PASSWORD": "TAPO_CAM_PASSWORD"}


def parse_env_text(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines. Supports comments, `export`, and quoted values."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key:
            out[key] = value
    return out


def load_env_file(path: Path) -> dict[str, str]:
    try:
        return parse_env_text(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


@dataclass
class Config:
    host: str = ""
    user: str = ""
    password: str = field(default="", repr=False)
    port: int = DEFAULT_PORT
    stream: str = "stream1"

    def missing(self) -> list[str]:
        return [k for k, v in zip(KEYS, (self.host, self.user, self.password)) if not v]

    @property
    def configured(self) -> bool:
        return not self.missing()

    def rtsp_url(self) -> str:
        return (f"rtsp://{quote(self.user, safe='')}:{quote(self.password, safe='')}"
                f"@{self.host}:554/{self.stream}")

    def secrets(self) -> list[str]:
        return [s for s in (self.password, quote(self.password, safe=""), self.user) if s]

    def redact(self, text: object) -> str:
        return redact(str(text), self.secrets())


_URL_CREDS = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s@]*@")


def redact(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    """Strip user:pass@ from URLs and remove every known secret string."""
    text = _URL_CREDS.sub(r"\1***@", text)
    for secret in sorted(set(secrets), key=len, reverse=True):
        if secret:
            text = text.replace(secret, "***")
    return text


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Sandbox Tapo camera viewer (binds to 127.0.0.1 only).")
    p.add_argument("--port", type=int, default=None, help=f"HTTP port (default {DEFAULT_PORT}, or TAPO_VIEWER_PORT)")
    p.add_argument("--stream", choices=STREAMS, default=None, help="RTSP stream (default stream1)")
    p.add_argument("--env-file", default=None, help="path to the .env file (default: repo root, or TAPO_ENV_FILE)")
    return p


def load_config(argv: list[str] | None = None, environ: dict[str, str] | None = None) -> Config:
    """Real environment variables take precedence over .env values."""
    environ = dict(os.environ if environ is None else environ)
    args = build_parser().parse_args(argv)
    env_path = Path(args.env_file or environ.get("TAPO_ENV_FILE") or DEFAULT_ENV_FILE)
    file_vals = load_env_file(env_path)
    env_vals = {k: v for k, v in environ.items() if k.startswith("TAPO_") and v}
    merged = {**file_vals, **env_vals}
    # Per name: real env (canonical, then alias) beats .env (canonical, then alias).
    for key, alias in ALIASES.items():
        for source in (env_vals, file_vals):
            value = source.get(key) or source.get(alias)
            if value:
                merged[key] = value
                break
    port = args.port if args.port is not None else int(merged.get("TAPO_VIEWER_PORT") or DEFAULT_PORT)
    stream = args.stream or merged.get("TAPO_STREAM") or "stream1"
    if stream not in STREAMS:
        raise SystemExit(f"invalid stream {stream!r}; use one of {STREAMS}")
    return Config(merged.get("TAPO_HOST", ""), merged.get("TAPO_USER", ""),
                  merged.get("TAPO_PASSWORD", ""), port, stream)
