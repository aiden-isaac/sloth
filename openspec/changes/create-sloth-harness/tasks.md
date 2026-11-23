# Tasks

These tasks target the standalone Sloth project. Kensei is a read-only reference. Each implementation task includes its own checks; the final group covers integration across the completed features.

## 1. Standalone foundation

- [x] 1.1 Establish `~/Projects/sloth` as a separate Git project on implementation, initialize its OpenSpec root through the CLI, scaffold `create-sloth-harness`, and transfer this reviewed plan while preserving task IDs; verify `openspec context --json` and strict change validation resolve to Sloth and Kensei's working files are unchanged.
- [x] 1.2 Add the minimal Python package/entry point, explicit external-tool configuration, and CLI commands described in the design; verify installation and `sloth --help` from outside the source tree without importing Kensei or requiring a sibling Strata checkout, and document the Linux prerequisites and supported tool versions.

## 2. Reviewed plan readiness

- [x] 2.1 Implement OpenSpec root/schema discovery and required-artifact closure validation; add fixture tests for a missing root, missing transitive artifacts, valid optional skips, unsupported workflows/external roots, and CLI failures, verifying each refusal makes zero editing-model requests.
- [ ] 2.2 Validate versioned `runner.json`, planning-review attestation, numbered task correspondence, trusted verifier inputs, and argv fields; test malformed types, duplicate/missing IDs, protected-path overlaps across tasks, symlink/path escapes, supported file creation, and unsupported structural operations before any task file is created.
- [ ] 2.3 Resolve applicable project instructions, pin planning/verifier inputs and initial checkbox state, and distinguish baseline health from expected-red acceptance; test plan drift, permitted harness checkbox updates, absent read files, a failing baseline, and a healthy baseline with unfinished acceptance behavior, and document a complete planner handoff example.

## 3. Profiles, isolation, and request budgets

- [ ] 3.1 Implement explicit local model profiles and preflight for tools, storage, isolation, endpoint/model identity, budgets, and qualification state; test invalid/unsupported settings and endpoint/model mismatches without consuming editor attempts, and document profile fields without inheriting laptop-specific memory limits.
- [ ] 3.2 Port reviewed bubblewrap isolation with private environment, restricted editable file persistence, prepared runtime dependencies, and independent offline verification; run actual sandbox checks proving approved creation/editing works while host credentials, arbitrary network access, protected writes, and verifier scratch mutations cannot escape their boundaries.
- [ ] 3.3 Add the bounded local inference relay with actual-request context/output enforcement, model identity checks, allowlisted routes, nonstreaming response evidence, and verified token-count capability/fallback handling; test oversized requests, unavailable counts, malformed requests, output limits, and unavailable telemetry without forwarding an unsafe request.
- [ ] 3.4 Build fresh Aider invocations with selected instructions/files and bounded latest failure feedback, disable inherited chats/maps/provider configuration and uncontrolled internal retry, and enforce process deadlines; test two tasks and a repair attempt to prove prior conversations are absent, partial edits are retained, feedback stays bounded, and the external model server remains running.

## 4. Verified execution and recovery

- [ ] 4.1 Create run-specific worktrees/branches, restrictive state/log locations, and a single-writer lock; test two independent projects, preserved original-checkout edits, branch collisions, and rejected concurrent writers, and document run identity and storage locations.
- [ ] 4.2 Implement baseline execution, independent task checks, allowed-diff validation, and atomic code/checklist checkpoint commits with provenance; use real Aider against a deterministic fixture endpoint to reject a wrong patch, accept a repair, and confirm only approved files are committed with repository hooks disabled for harness commits.
- [ ] 4.3 Persist attempt starts and phase transitions atomically, enforce repair/reconnect budgets, and pause on repeated unchanged failures; test interrupted attempts, preflight outages, ambiguous in-flight failure, explicit truncation versus unknown failure, three-attempt exhaustion, and early no-progress stopping across process restarts.
- [ ] 4.4 Reconcile interrupted checks and commits against the pinned run history; inject interruptions before commit and after commit/before state update, verifying recovery without duplicate inference or commits, and verify unexpected HEAD/index/files and manual checkbox edits pause without data loss.
- [ ] 4.5 Implement final integration checks and review summaries; test that integration failure retains successful checkpoints and can be rechecked without repeating tasks, while a passing run reports its comparison base and branch without merging, pushing, or archiving, and document failure recovery.

## 5. Terminal supervision and OpenCode

- [ ] 5.1 Add curses project/change/profile selection, clear autonomous readiness diagnostics, and a live dashboard backed by runner state; exercise keyboard navigation, no-color status, resize/small-terminal behavior, diff/log inspection, and missing telemetry using a pseudo-terminal, and document key bindings.
- [ ] 5.2 Add the independent worker process and boundary-pause/immediate-stop controls with optional run duration; test responsive controls during a slow subprocess, child-process termination, observer exit, time-limit task boundaries, and continued availability of the separately running model server, and document unattended user-service invocation.
- [ ] 5.3 Launch real OpenCode with inherited terminal descriptors, an explicit local model, child-scoped configuration, and reliable terminal restoration; verify project selection and config precedence against installed OpenCode 1.17.9 in an isolated test environment, test missing/incompatible executables and launch errors, and document the supported version and interactive permission boundary.
- [ ] 5.4 Add quiescent autonomous-to-OpenCode handoff with a bounded brief and the run lock; test that no autonomous writer overlaps the interactive process, exiting OpenCode leaves execution paused, and direct OpenCode launch works without an OpenSpec proposal.
- [ ] 5.5 Implement manual-task verification/checkpointing after handoff, including exhausted-model-budget recovery; test approved repairs passing independent checks without inference and refusals for protected changes or unexpected commits, and document how to resume or begin a revised reviewed run.

## 6. Qualification and reporting

- [ ] 6.1 Implement `qualify` using a disposable two-stage edit/feedback/repair exercise and the real selected Aider endpoint, with an explicit qualification-only path that does not require prior qualification; verify the deterministic fixture covers repair, checkpoint, and completed-task resume, and document synthetic rejection and limited model-quality claims.
- [ ] 6.2 Bind qualification to effective profile/model/context/tool identity and report verified outcomes, attempts, phase duration, and available usage; test profile/tool changes invalidating qualification, missing metrics remaining unavailable, and fast incorrect edits remaining failures, and document undetectable same-ID model replacements.

## 7. Integrated acceptance

- [ ] 7.1 Run the full disposable-repository scenario through the CLI and TUI: reject an incomplete plan, execute a reviewed multi-task change, interrupt/resume it, verify a manual repair, and finish integration; confirm preserved original files, correct commit/checklist history, responsive controls, retained logs, and zero duplicate completed-task requests.
- [ ] 7.2 Qualify one actually loaded BigMoeOnEdge profile using its measured served context and record the result; then smoke-test real OpenCode local-provider tool use, terminal restoration, and return to paused Sloth in a disposable project, recording any compatibility failure without claiming unattended readiness until the required checks pass.

## Workflow follow-up

- Review Sloth's implementation and resulting target-project branches before any merge or publication.
- Archive the change only after implementation and the project's review requirements are complete; keep the temporary Kensei planning copy identified as a reference to Sloth's authoritative change.
