# Infrastructure open questions

Backlog for the `infra-architect` agent (`.claude/agents/infra-architect.md`). Each item came from a code review of the agent guardrails and `tools/infra/inventory.py` (2026-11-29).

**How to work this list**

- Take one item at a time, in the priority order below, unless a human picks another.
- For a **decision** (D-items), give options with trade-offs and a recommendation, then ask the human. Don't decide alone. If the answer is significant, record it in an ADR (`docs/adr/`, status `proposed`).
- For a **work item** (W-items), plan it, get approval, implement it with tests, and run `python -m unittest discover -s tools/infra/tests`.
- When an item is done, set its status to `resolved`, with a link to the ADR, commit or answer. Don't delete it.
- Changes to `.claude/settings.json` deny rules always need a human decision (AGENTS.md).

## Decisions for a human

| ID | Question | Context | Status |
|---|---|---|---|
| D-01 | Do agent sessions on dev machines ever hold a kubeconfig or cloud credentials for shared or production clusters? | Prefix deny rules are a guardrail, not a sandbox: `kubectl.exe`, a full path, `bash -c '…'`, PowerShell `&` or a Python subprocess get past them. If agents never hold production credentials, document that as the real control and call the deny rules best-effort. If they do, we need stronger isolation (separate OS user, devcontainer without credentials, read-only RBAC). | open |
| D-02 | Should cloud CLIs (`az`, `aws`, `gcloud`) and other IaC tools (OpenTofu `tofu`, Terragrunt, OpenShift `oc`) be denied too? | Depends on the hosting model (README §8, still open). `infra-architect.md` already forbids mutating cloud CLI commands by instruction only. | open |
| D-03 | Should read-only diagnosis commands be allowed again? | `kubectl rollout status` / `history`, `terraform state list` / `show` are blocked as a side effect of denying `rollout` and `state`. Option: deny only the mutating sub-verbs (`rollout restart/undo/pause/resume`, `state rm/mv/push/replace-provider`). | open |
| D-04 | Should agents be allowed to debug the **local** cluster (kind/k3d under `deploy/local/`) with `kubectl exec` / `cp`? | The deny rules can't tell contexts apart. Options: keep denied; allow via a dedicated local kubeconfig path; or a wrapper script that refuses non-local contexts. | open |
| D-05 | Is anything stopping an agent from editing `.claude/settings.json` to remove the deny rules? | AGENTS.md says weakening them needs a human decision. Option: add `Edit(.claude/settings.json)` to `deny` (an `Edit(path)` rule covers every file-writing tool, Write included). Shell commands (`python -c`, `sed -i`, `Set-Content`) can still change the file, so this is a guardrail, with the same limits as D-01. | open |
| D-06 | Should internal (non customer-facing) workloads get an opt-out from the "≥ 2 replicas + PDB" rule? | `UPD-02` says customer-facing services. The inventory and the new-service chart guards FAIL every Deployment/StatefulSet, including internal workers. Option: a chart annotation or values flag (e.g. `heimdall.io/customer-facing: "false"`) honoured by the inventory and the chart guards. | open |
| D-07 | How do we switch a live service from fixed replicas to an HPA without a scale-down? | When `replicas` stops being rendered, Argo CD / kubectl may reset the Deployment to 1 before the HPA acts. Candidates: set the HPA `minReplicas` ≥ current replicas and add `ignoreDifferences` on `/spec/replicas`, or a two-step rollout. The new-service skill has a short "HPA migration" note; confirm and turn it into a runbook. | open |
| D-08 | Umbrella charts under `--render`: run `helm dependency build` first (like Argo CD), or skip umbrella charts? | Unbuilt `file://` dependencies make `helm template` fail and `--strict` exit 1. | open |
| D-09 | Will service charts ever live under `deploy/helm/charts/<svc>/`? | `find_charts` skips any `Chart.yaml` whose grandparent folder is `charts` (treated as a vendored subchart). If yes, the rule must change. | open |

## Work items

Priority: P1 before the first real deployment, P2 soon, P3 when convenient.

| ID | Prio | Item | Files | Status |
|---|---|---|---|---|
| W-01 | P1 | **Close deny-list gaps.** Add `kubectl run/expose/debug/attach/proxy/auth reconcile/certificate approve`, `helm test/push`, `argocd app edit/unset/delete-resource/actions run`, `argocd proj`, `argocd repo add/rm`, `argocd account`, `terraform refresh/force-unlock/workspace new/delete`, plus `kubectl.exe`/`helm.exe` and PowerShell `& kubectl` forms. Consider allowlisting read-only `kubectl`/`argocd` subcommands instead. Depends on D-02, D-03, D-04. | `.claude/settings.json` | open |
| W-02 | P1 | **Generate and test the deny list.** A script builds the rules from one table (CLI → verbs, both `cli verb *` and `cli * verb *`, Bash and PowerShell), and a unit test fails if `settings.json` drifts from it. | `tools/infra/`, `.claude/settings.json` | open |
| W-03 | P1 | **Make the docs honest.** AGENTS.md and `infra-architect.md` say the limits are "enforced". Reword to "guardrail, best-effort" and state the real control from D-01. | `AGENTS.md`, `.claude/agents/infra-architect.md` | open |
| W-04 | P2 | **Per-workload rendered checks.** In `render_checks`, run probes, preStop, `maxUnavailable: 0` and non-root on each rendered Deployment/StatefulSet; match each HPA's `scaleTargetRef` to its workload; include StatefulSets; report `replicas: 0` correctly (not "default 1"). Label static checks as hints in the output. | `tools/infra/inventory.py` | open |
| W-05 | P2 | **Tests for `--render`.** Mock `subprocess.run` / `shutil.which`: HPA + rendered replicas, replicas 1 without HPA, helm non-zero exit, helm missing (WARN), kubeconform pass/fail, PDB with `maxUnavailable: 0` but Deployment without strategy. | `tools/infra/tests/test_inventory.py` | open |
| W-06 | P2 | **Fix the mini YAML parser.** Allow blank and comment lines inside a block; read only first-level children (so `autoscaling.behavior.scaleDown.enabled` isn't taken for `autoscaling.enabled`); use `[ \t]*` instead of `\s*` after the colon in `scalar`. Add tests. | `tools/infra/inventory.py` | open |
| W-07 | P2 | **Argo CD scan.** Test `p.relative_to(root).parts` (a clone under a folder named `templates` currently hides everything), and report Applications found in app-of-apps chart `templates/` instead of skipping them silently. | `tools/infra/inventory.py` | open |
| W-08 | P3 | **Timeouts.** Pass `timeout=` (e.g. 120 s) to `helm template` and `kubeconform`; turn `TimeoutExpired` into a FAIL/WARN check. | `tools/infra/inventory.py` | open |
| W-09 | P3 | **ADR index drift.** Drop the hand-maintained table in `docs/adr/README.md` and point to the inventory, or generate it. | `docs/adr/README.md` | open |
| W-10 | P3 | **Render the real charts once Helm is installed.** Run `helm lint`, `helm template` and `kubeconform` on the new-service chart template; nothing has been rendered yet. | — | open |
