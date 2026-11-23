# Design

## Context

See `proposal.md` for motivation and `specs/` for the behavior contracts. Sloth is confirmed as a standalone product. Kensei is the reference implementation, not its installation directory or runtime dependency.

Observed reference behavior:

- `kensei.py` is a small Python runner tied to its own repository, sibling BigMoeOnEdge binary, local Aider environment, Godot installation, and Linux tools. Its `task_path`, `sandbox`, `editor`, and `run` functions provide reusable patterns for path checks, restricted writes, fresh conversations, and Git checkpoints.
- `test_kensei.py` already tests real Aider against a loopback fixture model, independent rejection followed by repair, offline verification, and completed-task resume. This measures orchestration, not model quality.
- Saved Strata trials include reasoning-only responses at output limits and plausible but incorrect deduplication functions. Qualification and acceptance must test behavior rather than generation speed alone.
- Installed OpenCode 1.17.9 accepts a project directory, `--model`, and `--prompt`. Its executable recognizes `OPENCODE_CONFIG`. Its installed interface and version must be tested; current online documentation can describe a different major version.
- The adjacent BigMoeOnEdge source exposes template/tokenization and input-token-count routes, but source presence does not establish that the installed release supports them. Capability checks must verify the running endpoint.

## Goals / Non-Goals

**Goals:**

- Keep the execution core usable without a dashboard and independent of a particular target repository or model-weight location.
- Preserve Kensei's isolation and independent-check boundaries while making recovery explicit.
- Spend model context on reviewed implementation work, with deterministic orchestration outside the model.
- Make the Linux implementation small enough to understand and operate locally.

**Non-Goals:**

- A planner agent, arbitrary agent framework, custom inference engine, built-in model manager, or distributed scheduler.
- Automatic adaptation of ambiguous tasks, acceptance criteria, budgets, or model selection.
- Importing existing Kensei runs, renaming Kensei, or implementing Windows/macOS isolation in the first release.
- A nested OpenCode clone or a guarantee that every local model supports OpenCode tools.

## Decisions

### 1. Establish a separate planning and implementation home

The default proposed destination is `~/Projects/sloth`. This change is authored in Kensei only because it is the available planning root. Before implementation, create the standalone project through the OpenSpec CLI, scaffold the same change there with `openspec new change`, and transfer these reviewed artifacts while preserving all task IDs. Re-resolve context and validate there. Keep this original planning copy as a clearly identified reference; subsequent application and task updates use Sloth's copy only. Do not copy Kensei's dirty working files wholesale or initialize a project during this planning turn.

Alternative: implement an additional Sloth entry point inside Kensei. Rejected because the user selected a standalone project and the existing runner assumes its own checkout.

### 2. Use Python and subprocess interfaces

Use Python's standard library for CLI parsing, JSON state, locking, subprocesses, HTTP, and curses. Invoke installed Aider, Git, OpenSpec, OpenCode, and Linux isolation tools through argv arrays. Start with a few concrete modules for plan validation, execution/recovery, and the terminal interface; share the same execution functions between CLI and UI. Reuse reference logic after review rather than introducing adapter or plugin hierarchies.

Proposed commands are a default TUI with `--project`, `run CHANGE --profile NAME`, `resume RUN`, `verify RUN` for paused manual work or final checks, and `qualify PROFILE`. Inspection and pause/stop are UI actions over persisted run state. A noninteractive run can be supervised with existing `systemd-run --user` and sleep-inhibition tools.

Alternative: add Textual or another agent SDK immediately. Curses and subprocesses meet the initial requirements without another framework dependency. A richer UI can be justified later by concrete accessibility or maintenance issues.

### 3. Extend Kensei's explicit execution contract

Target projects commit a versioned `runner.json` beside their OpenSpec change. Version 1 contains:

```json
{
  "version": 1,
  "planning_review": {
    "planner_model": "model used by the external planner or reviewer",
    "reviewed_by": "person accepting the package for execution"
  },
  "verify_files": ["verification/check-example.py"],
  "baseline_check": ["python3", "verification/check-example.py", "baseline"],
  "final_check": ["python3", "verification/check-example.py", "integration"],
  "tasks": {
    "1.1": {
      "edit": ["src/example.py"],
      "read": ["openspec/changes/example/specs/example/spec.md"],
      "acceptance": "Externally observable behavior and relevant edge cases.",
      "check": ["python3", "verification/check-example.py", "task-1.1"]
    }
  }
}
```

`verify_files` declares trusted check scripts, fixtures, and helper inputs that must remain protected across all tasks; code under test remains editable. Executables and required dependencies are prepared before the run. The external smarter planner supplies this contract and independent checks. Sloth validates it but does not generate it. The review fields are human attestations, not a model-ranking or identity-verification mechanism.

The checklist is the scheduling order, so no dependency graph is needed. Every numbered task has one contract entry, including reviewed tasks already checked at the starting revision. Reject ambiguous IDs and mixed unsupported checkbox formats. Previously checked tasks are recorded as starting state; new completion requires Sloth checkpoints.

Resolve OpenSpec through `context`, `status`, and `validate`, reading actual returned paths and artifact dependency edges. Initially support repo-local spec-driven projects only; report external planning roots or other schemas as unsupported instead of guessing. Do not equate one `done` artifact with a complete required dependency closure. Optional artifacts legitimately skipped by the workflow remain skipped.

Before scheduling, validate every contract entry, instruction file, read input, verifier, and argv. Baseline health is checked separately from task acceptance, allowing a new behavior's tests to begin red. Pin the starting commit and hashes of all planning and verifier inputs. Normalize only checkbox state in task text when comparing plan identity; independently reconcile completion against starting state and run commits.

Alternative: let the worker discover files, invent checks, and interpret the whole proposal on every turn. Explicit contracts reduce ambiguity and repeated inference for slow models.

### 4. Keep inference warm and context bounded

Profiles are explicit JSON records in the user's Sloth config directory. They select a loopback endpoint, exact served model ID, context/output limits, edit format, attempt timeout, and supported reasoning options. Start from the reference's 30-minute subprocess deadline and three-attempt task budget; expose effective values before running. Do not hard-code the laptop's memory limits as universal hardware requirements.

Build a fresh prompt per attempt from the selected task, relevant read-only spec files, applicable ancestor/scoped `AGENTS.md` instructions, current files, and at most 2,500 bytes of relevant failure feedback. Aider receives no restored history, unrestricted map, automatic commits, automatic tests, update checks, or ambient provider configuration. The runner owns checks and commits. Do not reinsert entire earlier failure transcripts on successive retries.

Preflight lists context contributions and reserves output capacity. A bounded local relay checks actual outgoing text-chat requests, including Aider's own system messages and any internal repair requests, before forwarding them. Use the running model's verified template/tokenization interface when available. Otherwise require a qualified tokenizer or a documented conservative upper bound for that profile; if no defensible count is available, block unattended execution. Never silently truncate requirements. Cap Aider's own reflection retries so nested repair cannot evade task deadlines and attempt limits.

Keep nonstreaming requests initially, matching Kensei. Record available response usage, finish reason, and request duration at the relay; do not infer hidden reasoning progress. Fresh conversations reset logical history, not the server process or its model. Prefix-cache benefits are opportunistic and measured rather than promised.

[Aider's model-settings documentation](https://aider.chat/docs/config/adv-model-settings) states that metadata alone does not enforce token limits, which is why Sloth owns request-budget enforcement.

### 5. Preserve independent checks and restricted persistence

Reuse Linux bubblewrap isolation, a private home, cleared environment, offline verifier scratch space, and a fixed local inference relay. Persist editor results only for explicitly validated editable files; newly created files must have safe non-symlink parents. Reject symlinks, path escapes, protected metadata, and verifier/edit overlaps across the entire contract. Supply applicable project instructions read-only. Host credentials and unrelated home directories are never mounted.

Retain the reference's file bindings for the first implementation. This supports regular-file content changes and creation; contracts requiring directory moves, symlinks, or file deletion must receive a clear unsupported-operation error instead of partial execution. This is an explicit first-release limit to replace with validated scratch-diff export when structural edits are required.

Check the allowed diff after each editor invocation, then run the task check in a fresh offline scratch view. Stage only the allowed files and the harness-owned checkbox update. Commit with run/task/profile/plan identity and attempt or manual-repair attribution. Disable repository commit hooks for these harness-owned commits without changing global Git configuration. A final integration failure preserves successful task commits and keeps the run in a needs-attention state.

Alternative: trust editor completion or allow the worker to rewrite its own acceptance checks. Independent oracles are necessary given the observed semantic mistakes.

### 6. Use atomic state plus Git checkpoints for recovery

Store worktrees, a restrictive-permission run record, per-attempt logs, and a lock under `$XDG_STATE_HOME/sloth` or the standard home-state fallback, namespaced by canonical project identity and run ID. Branch names include change name and a short run ID. The target checkout and Sloth installation remain separate.

Use one atomically replaced JSON state file, persisted before launching each attempt, plus diagnostic JSONL events. Git commits are the durable completion evidence; events aid inspection rather than creating a second completion authority. Write state through a temporary sibling, flush, replace, and sync where necessary. Include the expected HEAD, last verified commit, attempt input/content hashes, current phase, outcome, and the exact contract/profile identity.

```text
preflight --> baseline --> editing --> checking --> checkpoint --> next task
                            |           |                          |
                            +--> repair +                          v
                                  |                         integration
                                  v                          |       |
                               paused                     ready   paused
                                  |
                         OpenCode/manual repair
                                  |
                         verify --> checkpoint
```

On restart, acquire the run lock, validate pinned inputs and identity, and compare worktree/index/HEAD to recorded phases. A matching checkpoint ahead of stale JSON is recovered without editing again. An interrupted check can rerun without an editor call. A checked but uncommitted allowed diff can be reverified and checkpointed. Unexpected commits, files, or unchecked completion claims pause without resetting anything. Never infer completion from a log or checkbox alone.

A failed editor invocation consumes its pre-recorded attempt. Pre-request connectivity checks have their own short bounded reconnect policy. Do not retry an ambiguous in-flight request invisibly. Two consecutive identical content/failure hashes pause early. When evidence cannot distinguish truncation from another editor error, retain the evidence and label the classification unknown.

Alternative: SQLite plus a separate task scheduler. A single-writer JSON record, bounded logs, and Git already supply the required state boundaries.

### 7. Separate terminal observation from the writer

Run the worker as its own process with stdout/stderr directed to retained logs. The curses dashboard observes atomic state and submits pause/stop requests through a small per-run control file that the worker polls while supervising subprocesses. Only the worker writes authoritative state. Closing an observer does not kill a separately started run; no new service daemon is necessary.

Pause means finish the current task within existing limits and stop scheduling. Immediate stop terminates owned editor/verifier process groups with a bounded grace period; the external inference server is never an owned child. A run-duration limit stops new tasks at task boundaries and is not a promise of a hard wall-clock cutoff. UI polling must remain responsive during generation, verification, log inspection, and resize.

Use text labels as well as optional colors, visible key help, and a compact small-terminal view. The minimum useful dashboard shows phase and elapsed/last-observed-activity times even when the backend supplies no token telemetry.

### 8. Give the terminal to real OpenCode

Direct interactive mode needs a project and local profile, not an implementation-ready plan or Aider qualification. For handoff, first quiesce the autonomous process and acquire the same run lock before launching another writer. Save a bounded brief outside tracked task files; supply its content with `--prompt`, referencing the worktree and full retained logs/diff where the bounded brief omits detail.

Suspend curses, invoke `opencode <project-or-worktree> --model <sloth-provider/model> --prompt <brief>` with inherited terminal descriptors, and restore terminal settings in a `finally` path. Generate a temporary child-scoped config through the installed version's `OPENCODE_CONFIG` support, using a unique local provider and explicit model/budget settings. Test its precedence and provider schema against supported OpenCode 1.17.9; refuse an incompatible version/config instead of rewriting global settings or falling back to a hosted provider. Current [OpenCode configuration documentation](https://opencode.ai/docs/config/) describes configuration precedence and has changed since some installed releases; installed-version integration tests are required.

OpenCode is an interactive user-controlled session governed by its own permissions; Sloth's autonomous sandbox guarantee does not extend to it. Returning always leaves autonomous work paused. `verify` accepts only the current task's permitted diff, reruns its independent check, records a manual checkpoint, and leaves all other history or planning changes for explicit reconciliation. Exhausted model attempts do not prevent manual verification.

### 9. Qualify orchestration and model behavior separately

Port the reference's deterministic fake-endpoint exercise to Sloth's portable Python fixture, independent of Godot: real Aider first receives an invalid behavioral patch, then a valid repair. This covers retry feedback, sandboxing, checkpoints, and resume without large weights.

For live profile qualification, use a disposable two-stage task: make a small observable edit, then apply a predeclared second-stage correction returned as independent checker feedback. The exercise labels that forced intermediate rejection as synthetic. Successful repair, checkpoint, and completed-task resume are required before recording qualification; it does not claim that the model naturally made or recognized an error. Bind results to the effective profile, model identity, served context, tool versions, and any available engine/model-build fingerprint. Requalification is required when those recorded inputs change; undetectable weight replacement under an unchanged server identity remains a documented limitation.

Reports retain verified outcomes and total elapsed time, plus prefill/decode/usage metrics only when actually supplied. OpenCode tool use gets a separate disposable manual smoke check because Aider's diff protocol does not exercise tool calling.

## Risks / Trade-offs

- **Incomplete external planning** -> Refuse ambiguous or missing task contracts; require the stronger planner to resolve them. Readiness checks can verify structure and the supplied review record, not the plan's intelligence or semantic completeness.
- **Bad acceptance oracle** -> Protect independent scripts and include edge cases prepared by the planner. A passing check is limited to what it actually tests.
- **Context counting differs by backend version** -> Probe live interfaces, qualify a defensible fallback, include actual Aider protocol overhead, and block unsupported counting rather than claiming precision.
- **Slow reasoning consumes the response ceiling** -> Report observed truncation, keep explicit budgets, and request a revised profile/task instead of automatically spending more time or switching models.
- **Aider/OpenCode behavior changes** -> Test and record supported tool versions and config precedence. Keep integrations subprocess-based and small.
- **Structural file edits exceed initial binding support** -> Fail early and preserve work; later scratch-diff export must maintain the same protected-path checks.
- **Detached work, log growth, and laptop sleep** -> Retain discoverable run IDs and restrictive log permissions, bound prompt feedback and displayed tails, and document host service/resource/sleep settings. Do not enable system-wide settings automatically.

## Migration Plan

1. On an explicit implementation request, establish the standalone Sloth repository and OpenSpec planning root, scaffold and transfer this change, validate it, and continue from that authoritative destination. Leave Kensei and its existing uncommitted work intact.
2. Implement plan validation and the headless verified runner before adding the dashboard and interactive handoff. Use disposable repositories for development checks.
3. Pass deterministic lifecycle/isolation/recovery tests, then qualify one actually loaded BigMoeOnEdge profile and smoke-test the real OpenCode terminal handoff before claiming unattended readiness.
4. Roll back by stopping Sloth's owned runner processes and returning to the untouched original checkout. Keep branches, worktrees, and logs for review; removal and merging remain explicit user actions.
