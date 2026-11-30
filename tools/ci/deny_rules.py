#!/usr/bin/env python3
"""Generate the live-CI deny rules in .claude/settings.json (ci-engineer guardrail). Stdlib only.

The rules are a guardrail against mistakes, not a sandbox. They block:
  * gh: secrets and variables (also reads through `gh api`), enabling or disabling workflows, deleting runs and
    caches, repository settings, deletion and renames, rulesets, releases, `gh pr merge --admin`, and every
    `gh api` call with a write flag (-f, -F, -X, --method, --field, --raw-field, --input) or GraphQL;
  * jenkins-cli: job, credential, plugin, node, script, reload, shutdown and restart verbs;
  * HTTP clients (curl, wget, Invoke-WebRequest, Invoke-RestMethod, iwr, irm): every call to api.github.com
    or uploads.github.com (reads go through `gh`), and Jenkins write endpoints, whatever the flags.

Matching is case-sensitive for Bash and not for PowerShell (checked live, 2026-11-30). In Git Bash on
Windows `CURL` still runs curl, so Bash rules list the common spellings; arbitrary mixed case is not covered.
Jenkins paths match on any host, so e.g. `curl http://localhost:8000/enabled` is denied too, and so is any
command with a word ending in irm/iwr before such a path (`echo confirm .../credentials`): accepted
trade-offs, since the Jenkins host isn't known here.

The script only adds: it owns exactly the rules it generates, and never removes a rule from settings.json
(hand-written rules stay, before the generated ones). Removing a rule is a human's decision, by hand.

Usage:
  python tools/ci/deny_rules.py           # exit 1 if a generated rule is missing (order is ignored)
  python tools/ci/deny_rules.py --write   # add the missing rules (and move the generated ones to the end)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SETTINGS = Path(__file__).resolve().parents[2] / ".claude" / "settings.json"
TOOLS = ("Bash", "PowerShell")

GH_VERBS = ("secret", "variable", "workflow enable", "workflow disable", "run delete", "cache delete",
            "repo edit", "repo delete", "repo archive", "repo unarchive", "repo rename", "repo deploy-key",
            "release create", "release delete", "release edit", "release upload", "ruleset")
GH_API_FLAGS = ("-f", "-F", "-X", "--method", "--field", "--raw-field", "--input")
JENKINS_CLI = ("create-job", "update-job", "delete-job", "copy-job", "disable-job", "enable-job", "delete-builds",
               "set-build-result", "create-credentials", "update-credentials", "delete-credentials",
               "install-plugin", "disable-plugin", "enable-plugin", "groovy", "reload-configuration", "reload-job",
               "restart", "shutdown", "quiet-down", "create-node", "delete-node", "update-node", "offline-node",
               "online-node", "connect-node", "disconnect-node")
# paths that change Jenkins (Stapler URLs are case-sensitive, so one spelling each)
JENKINS_PATHS = ("/scriptText", "/script?", "config.xml", "/createItem", "/doDelete", "/configSubmit",
                 "/restart", "/safeRestart", "/quietDown", "/cancelQuietDown", "/exit", "/safeExit", "/reload",
                 "/disable", "/enable", "/toggleOffline", "/doDisconnect", "/credentials", "/pluginManager")
GITHUB_HOSTS = ("api.github.com", "uploads.github.com")
CLIENTS = {
    "PowerShell": ("curl", "wget", "Invoke-WebRequest", "Invoke-RestMethod", "iwr", "irm"),
    "Bash": ("curl", "CURL", "Curl", "wget", "WGET", "Wget", "Invoke-WebRequest", "invoke-webrequest",
             "Invoke-RestMethod", "invoke-restmethod", "iwr", "irm"),
}

def rules() -> list[str]:
    out: list[str] = []
    for tool in TOOLS:
        body = []
        for verb in GH_VERBS:
            body += [f"gh {verb} *", f"gh * {verb} *"]
        body += ["gh pr merge *--admin*", "gh pr merge --admin*", "gh * pr merge *--admin*"]
        body += ["gh api graphql*", "gh api *variables*", "gh api *secrets*"]
        for flag in GH_API_FLAGS:
            body += [f"gh api * {flag}*" if flag.startswith("-") and len(flag) == 2 else f"gh api *{flag}*",
                     f"gh api {flag}*"]
        body += [f"*jenkins-cli*{verb}*" for verb in JENKINS_CLI]
        for client in CLIENTS[tool]:
            sep = " " if client in ("iwr", "irm") else ""  # `irm ` so "irmx" doesn't match ("confirm " still does)
            body += [f"*{client}{sep}*{host}*" for host in GITHUB_HOSTS]
            body += [f"*{client}{sep}*{path}*" for path in JENKINS_PATHS]
        out += [f"{tool}({b})" for b in dict.fromkeys(body)]
    return out


def merged(deny: list[str]) -> list[str]:
    generated = rules()
    owned = set(generated)
    return [r for r in deny if r not in owned] + generated


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true",
                    help="add missing CI rules (generated ones last); never removes a rule")
    ap.add_argument("--settings", type=Path, default=SETTINGS)
    a = ap.parse_args(argv)
    data = json.loads(a.settings.read_text(encoding="utf-8"))
    deny = data.setdefault("permissions", {}).setdefault("deny", [])
    want = merged(deny)
    missing = [r for r in want if r not in deny]
    if not missing and (not a.write or deny == want):  # order doesn't matter for checking
        print(f"OK: {len(rules())} CI deny rules present")
        return 0
    if not a.write:
        print(f"settings.json lacks {len(missing)} CI deny rules; run python tools/ci/deny_rules.py --write")
        for r in missing[:20]:
            print(f"  missing: {r}")
        return 1
    data["permissions"]["deny"] = want
    a.settings.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    print(f"wrote {len(rules())} CI deny rules ({len(want)} in total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
