# Proposal

## Why

Slow local MoE models need small implementation tasks, bounded context, independent verification, and recoverable execution to make unattended coding useful. Kensei demonstrates this on one laptop; Sloth will provide the same discipline as a standalone terminal harness usable against selected Git projects and the BigMoeOnEdge models tested in `~/Projects/strata-test`.

## What Changes

- Create a standalone Sloth project, initially targeting Linux, with a terminal UI offering autonomous Aider execution or the actual OpenCode application.
- Require a completed OpenSpec implementation package and an explicit record that a smarter model prepared or reviewed it before autonomous execution. Sloth does not author or repair planning artifacts.
- Execute numbered tasks sequentially using fresh Aider context, selected files, acceptance criteria, and bounded repair feedback while keeping the inference server running.
- Verify edits independently, checkpoint each successful task on a change-specific branch and worktree, and finish with an integration check and review summary.
- Persist attempts and recovery state; provide pause, stop, resume, diff/log inspection, and manual escalation into OpenCode.
- Support explicit local model profiles, resource preflight, and a disposable compatibility exercise before unattended use. Expose observed progress without inventing backend telemetry.
- Keep the first release to one worker, one selected change per run, and human-controlled integration. Parallel agents, automatic stronger-model escalation, automatic merging, model downloads, and non-Linux sandbox implementations are deferred.

## Capabilities

### New Capabilities

- `plan-readiness`: Validate reviewed OpenSpec artifacts, task execution contracts, and immutable planning inputs before work starts or resumes.
- `task-execution`: Run bounded Aider tasks with restricted writes, independent checks, and verified Git checkpoints.
- `run-recovery`: Persist run identity, attempts, failures, and checkpoints for safe interruption, resumption, and manual repair.
- `terminal-workflow`: Select projects and modes, observe and control runs, and hand the terminal to real OpenCode.
- `model-profiles`: Configure local inference compatibility and budgets, check prerequisites, and qualify profiles with an actual edit/check/repair exercise.

### Modified Capabilities

None. This OpenSpec root has no existing capability specs, and Sloth is a separate product rather than a Kensei migration.

## Impact

Planning artifacts live temporarily in Kensei's OpenSpec root. Implementation will establish a separate Sloth repository and planning root before application; it will reuse reviewed Kensei runner and fixture patterns without importing Kensei at runtime or modifying its working files.

Sloth will interact with target Git repositories, OpenSpec CLI, Aider, OpenCode, a separately running loopback BigMoeOnEdge endpoint, and Linux isolation/process tools. Python's standard library, including curses, is the proposed UI/runtime foundation; Aider remains an external installed tool. Engine binaries and GGUF weights stay outside Sloth and target repositories.
