# Sloth harness — status and capabilities report

*Read-only investigation. No files were modified.*

## Summary answer

**Sloth is a working, test-backed v0.1.0 terminal harness** for running small, reviewed OpenSpec coding tasks on slow local models, with independent verification and Git checkpoints. Both of its OpenSpec change proposals — `create-sloth-harness` (the core single-worker harness) and `host-model-fleet` (a multi-machine coordinator) — show **every task checkbox checked (100% by the authors' own tally)**. The full test suite **passes: 59 tests + 31 subtests, ~173s** (`python -m pytest`). There are no stub modules, TODO/FIXME markers, or unimplemented placeholders in `sloth/`.

Two caveats temper the "complete" tally:
1. The checkboxes are the implementers' self-assessment, not an independent audit. The project's own workflow follow-up (`create-sloth-harness/tasks.md`) still lists *"Review Sloth's implementation and resulting target-project branches before any merge"* and *"Archive the change only after review"* as outstanding — and `openspec/changes/archive/` is empty, so neither change has been archived/closed.
2. Real end-to-end use needs external infrastructure that this repo deliberately does not ship: Aider 0.86.2, OpenCode 1.17.9, bubblewrap, systemd socket tools, Podman (fleet), and a running local model server. The harness runs installed engines/weights; it never downloads them.

---

## Purpose

Slow local MoE models only become useful for unattended coding when work is cut into small tasks with bounded context, verified independently, and made recoverable after interruption. Sloth packages that discipline as a **standalone Linux terminal harness** usable against any selected Git project (README.md; `create-sloth-harness/proposal.md`). It executes numbered OpenSpec tasks with fresh Aider processes, verifies edits in an isolated sandbox, checkpoints each success on a dedicated branch/worktree, and can hand the terminal to the real OpenCode TUI for manual work. The second change, `host-model-fleet`, adds a browser-controlled coordinator that distributes tasks across several model "lanes" (laptop / homelab / subscription) so the laptop can disconnect while work continues (`host-model-fleet/proposal.md`).

Package metadata: `sloth-harness` v0.1.0, Python ≥3.11, **zero runtime dependencies** (standard library only, including curses), single console script `sloth = sloth.cli:main` (`pyproject.toml`).

---

## Capabilities (what works today)

Grounded in the implementation modules and their passing tests:

- **Reviewed-plan gating.** Validates repo-local, spec-driven OpenSpec changes: artifact-closure, strict `openspec validate`, a versioned `runner.json` contract with planner-review attestation, numbered-task correspondence, protected-path/symlink/hard-link/path-escape rejection, and input pinning via SHA-256 fingerprints (`plan.py`). Refusals happen **before any editor request**.
- **Local model profiles & preflight.** Explicit loopback-HTTP profiles (endpoint/model/context/output/edit_format/timeout), tool-version identity, disk/isolation preflight, served-context check, and a qualification gate (`profiles.py`).
- **Bubblewrap isolation.** `--unshare-all` sandbox with a tmpfs overlay project, hidden `.git`, read-only `/usr`, private `$HOME`, and narrowly bound editable files + explicitly listed read-only runtime paths (`isolation.py`). Used for both the editor and independent checks.
- **Bounded inference relay.** A single-attempt Unix-socket bridge that enforces one nonstreaming text completion, rejects tools/streaming/n≠1, verifies model identity, counts actual prompt tokens (with a template+tokenizer fallback), and enforces context/output budgets (`relay.py`).
- **Fresh Aider invocation.** Each attempt spins up Aider with reflections/retries disabled, no inherited chat/map/provider config, process-group deadline, and bounded last-failure feedback (`editor.py`, `runner.py`).
- **Verified execution loop.** Baseline health check, per-task independent acceptance check, allowed-diff enforcement, atomic code+checklist checkpoint commits with provenance trailers, 3-attempt cap, early stop on identical repeated failures, and a final integration check that gates readiness without merging/pushing (`runner.py`).
- **Crash recovery.** Reconciles interrupted checks/commits against pinned history; recognizes a durable pending commit; refuses to adopt unknown HEAD/index/checkbox edits (`runner.py` `reconcile`; `state.py`).
- **Run ownership.** Per-run worktree/branch `sloth/CHANGE/RUN-ID`, single-writer flock, atomic state writes under `$XDG_STATE_HOME/sloth/runs` (`state.py`).
- **Draft mode.** One unchecked editor attempt per task from a `sloth-draft.json` brief, for greenfield/exploratory projects (`draft.py`, `runner.py`).
- **Qualification.** A disposable two-stage edit/feedback/repair exercise against the real Aider+model, plus a completed-task resume replay (`qualification.py`).
- **Terminal dashboard.** curses UI for project/change/profile/run selection, live status, diff/log inspection, pause/stop/resume/verify, new-project creation, model-server launch via `systemd-run --user`, profile discovery, and OpenCode handoff; no-color and small-terminal views (`ui.py`).
- **Real OpenCode launch.** Version-pinned (1.17.9) launch with temporary local-provider settings, isolated config home, and reliable terminal restoration; quiescent handoff of a paused worktree under the run lock (`opencode.py`, `handoff.py`).
- **Measured reporting.** Verified task counts, attempt counts, durations, and reported token usage — explicitly labeling absent backend telemetry "unavailable" rather than inventing it (`report.py`).
- **Hosted fleet coordinator.** Loopback HTTP dashboard (port 8879) with Basic-auth + CSRF, lane discovery every 10s, capability-floor dispatch, manual assignment / drain / offline, exploration→proposal→approval review gates, question/clarification flow, existing-project import on a dedicated branch, and Podman-sandboxed acceptance checks (`fleet.py`, `fleet_service.py`). Subscription lane drives Codex (`gpt-6.2-sol`); local/homelab lanes use OpenAI-compatible endpoints.

**CLI surface** (`cli.py`): `sloth` with global `--project` / `--config` / `--version`, and subcommands:
- `run CHANGE --profile NAME [--draft] [--brief] [--duration S]`
- `resume RUN [--duration S]`
- `verify RUN`
- `qualify PROFILE`
- no subcommand → launches the curses dashboard (requires a TTY)

The fleet coordinator has **no console-script entry point**; it is started as a service via `python -m sloth.fleet_service` (`deploy/sloth-fleet.service`).

---

## Progress by OpenSpec change

| Change | Tasks checked | Rough completion | Specs present |
|---|---|---|---|
| `create-sloth-harness` | all of §1–§7 (7 groups, ~26 numbered tasks) | **~100% by author tally** | 5 capability specs: model-profiles, plan-readiness, run-recovery, task-execution, terminal-workflow |
| `host-model-fleet` | 1.1–1.5, all checked | **~100% by author tally** | 1 spec: fleet-coordination |

**`create-sloth-harness`** (`openspec/changes/create-sloth-harness/tasks.md`): every task `[x]`, spanning standalone foundation (1.x), reviewed-plan readiness (2.x), profiles/isolation/relay/Aider (3.x), verified execution & recovery (4.x), terminal supervision & OpenCode (5.x), qualification & reporting (6.x), and integrated acceptance (7.x). Git log confirms sequential landing through `7.2 Verify real BigMoeOnEdge qualification and actual OpenCode tool handoff`.

**`host-model-fleet`** (`openspec/changes/host-model-fleet/tasks.md`): all five implementation tasks `[x]` — model/subscription discovery, capability-aware dispatch/drain/cutoff, OpenSpec plan generation+validation+per-task checks, authenticated browser controls + user services, and the concurrency/takeover/stale-result/dependency scenarios. Git log shows the fleet work landed after the harness (`f4043f2 Host an availability-aware OpenSpec model fleet on Jarlaxle` through `ee8fd1e`).

**Not yet done (process, not code):** neither change is archived (`openspec/changes/archive/` is empty), and both carry an explicit "review before merge/publish" follow-up. So these are **implementation-complete but not yet reviewed/closed** per the project's own workflow.

---

## Subsystem map

Core harness (`create-sloth-harness`), by functional group:

| Group | Modules | Role |
|---|---|---|
| Entry / config | `cli.py`, `config.py`, `__main__.py`, `__init__.py` | Argparse CLI, JSON config (tools/profiles/runtime_paths), version 0.1.0 |
| Plan readiness | `plan.py` (251 LoC) | OpenSpec discovery, `runner.json` contract, path safety, input fingerprint/pinning, baseline |
| Model profiles | `profiles.py` (144) | Profile validation, loopback endpoint, tool identity, preflight, qualification gate |
| Isolation | `isolation.py` (36) | bubblewrap sandbox shared by editor + checks |
| Inference relay | `relay.py` (134) | Single-attempt bounded chat bridge, token counting/fallback, budget enforcement |
| Editor | `editor.py` (129) | Fresh Aider process assembly, tokenizer cache prep, deadline execution |
| Execution/recovery | `runner.py` (396), `state.py` (110), `control.py` (37) | Sequential verified loop, checkpoints, reconcile/resume, run records, pause/stop IPC |
| Draft | `draft.py` (59) | `sloth-draft.json` brief → unchecked per-task attempts |
| Qualification | `qualification.py` (96) | Disposable 2-stage edit/repair exercise + resume replay |
| Reporting | `report.py` (34) | Measured durations/tokens, telemetry marked unavailable when absent |
| Terminal UI | `ui.py` (436) | curses dashboard: selection, status, diff/log, controls, new project, model launch |
| OpenCode | `opencode.py` (76), `handoff.py` (59) | Version-pinned launch, local-provider config, quiescent paused-worktree handoff |

Fleet (`host-model-fleet`):

| Module | Role |
|---|---|
| `fleet.py` (382) | Single-writer coordinator: project store, create/import, review gates, task graph, capability-floor claim/assign, worktree+Podman acceptance, ff-only merge |
| `fleet_service.py` (360) | Loopback HTTP dashboard (Basic-auth+CSRF, port 8879), lane monitors, model/Codex discovery, leased generation subprocess, deploy entry (`__main__`) |

Supporting artifacts: `docs/` (planning, profiles, runs, fleet, live-verification), `examples/local-coder30.json` (Qwen3-Coder-30B profile), `deploy/` (3 systemd units + `fleet-jarlaxle.json`).

---

## Test coverage

**Suite: 59 tests + 31 subtests, all passing in ~173s** (`cd /home/aiden/Projects/sloth && python -m pytest`). Collected via `python -m pytest --collect-only -q` → 59 tests.

Test counts per file (`def test_` count):

| File | Tests | Covers |
|---|---|---|
| `test_plan.py` | 15 | Contract validation, path safety, pinning, title drift — the largest, most-exercised module |
| `test_recovery.py` | 4 | Commit/state interruption, precommit staging, unknown-history rejection |
| `test_retries.py` | 4 | Failure classification, exhaustion-across-restart, early stop, outage not charged |
| `test_draft.py` | 4 | Draft brief/manifest handling |
| `test_opencode.py` | 4 | Config precedence, version gate, launch errors |
| `test_control.py`, `test_isolation.py`, `test_profiles.py`, `test_relay.py` | 3 each | Pause/stop IPC; sandbox; profile/budget/qualification; relay safety + telemetry |
| `test_config.py`, `test_editor.py`, `test_report.py`, `test_state.py`, `test_fleet.py` | 2 each | Config; Aider assembly; metrics; run locks/branch conflicts; fleet concurrency + import (with 31 subtests) |
| `test_handoff.py`, `test_integration.py`, `test_manual.py`, `test_qualification.py`, `test_runner.py`, `test_ui.py` | 1 each | Handoff brief; full CLI/TUI lifecycle; manual repair; real-Aider qualification; real-Aider reject→checkpoint; curses readiness |

**Coverage story:** every `sloth/*.py` module except the thin `__init__`/`__main__` has a dedicated `test_*.py`, plus `test_integration.py` for the end-to-end lifecycle. `tests/model.py` provides a deterministic fixture model server; `tests/helpers.py` builds a fixture OpenSpec package. Several tests (`test_runner`, `test_qualification`, `test_integration`) invoke **real Aider** against the fixture endpoint, which is why the suite takes ~3 minutes rather than seconds. The fleet tests mock `openspec`/`podman` subprocess calls but exercise the real Git worktree/merge logic. This is a mature, behavior-focused suite, not smoke tests.

---

## In-progress / planned work

No code-level stubs or TODO/FIXME markers exist in `sloth/` (verified by grep). What remains is process and scope, not missing implementation:

1. **Independent review and archival.** Both OpenSpec changes list a review-before-merge follow-up and are **not archived** (`archive/` empty). The author tally says done; an independent review has not been recorded.
2. **Explicitly deferred scope** (`create-sloth-harness/proposal.md`): parallel agents within a single run, automatic stronger-model escalation, automatic merging, model downloads, and non-Linux sandbox implementations. Only `diff` edit format is supported (`profiles.py`). Integration is human-controlled by design — Sloth never merges/pushes/archives.
3. **Heavy external prerequisites, unverified in this environment.** Full operation requires Aider 0.86.2, OpenCode 1.17.9 (hard-pinned in `opencode.py`), bubblewrap, GNU timeout, systemd socket-activate/proxyd, and (fleet) Podman + a `SLOTH_CHECK_IMAGE`. The README's "first run" path assumes a separately started BigMoeOnEdge server. `docs/live-verification.json` records real-hardware verification results rather than this repo guaranteeing them.
4. **Fleet is deployment-specific.** `deploy/fleet-jarlaxle.json` and `docs/fleet.md` are wired to concrete hosts (Jarlaxle, Tailscale IPs, Cloudflare connectors, a `gpt-6.2-sol` Codex model). The coordinator has no `sloth`-CLI entry point; it is a systemd-run `python -m sloth.fleet_service` service. Adapting it to another environment is config work the docs describe but the repo cannot self-verify.

---

## Conclusions and recommendations

**State:** Sloth is a feature-complete v0.1.0 by its authors' task tally, with a genuinely thorough, fully-passing test suite covering every subsystem — including real-Aider and real-Git integration paths. It is well past prototype: the single-worker verified harness and the multi-lane fleet coordinator are both implemented and tested.

**Maturity gap:** "all checkboxes checked" ≠ "released/reviewed." The outstanding items are the project's own review-and-archive gates plus real-world validation against the pinned external tools, which this read-only pass could not exercise (no live model server, Aider, OpenCode, or Podman image invoked here).

**Recommendations (not implemented):**
- Run the project's documented live verification (`docs/live-verification.json`, README "first run") on a machine with the pinned toolchain to confirm the integration tests' real-world claims before any merge.
- Complete and record the independent implementation review the `tasks.md` workflow section calls for, then archive both changes so status is unambiguous.
- Consider a console-script or at least a documented wrapper for the fleet service to match the first-class `sloth` CLI, and generalize the hardcoded host/model details in `deploy/` + `docs/fleet.md` for reuse beyond the original laptop/Jarlaxle setup.
- Note the hard OpenCode 1.17.9 pin (`opencode.py`) as a maintenance liability; a newer OpenCode will be refused until re-qualified.
