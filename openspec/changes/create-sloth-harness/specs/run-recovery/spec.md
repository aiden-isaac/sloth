# Spec Delta

## Purpose

Preserve verified progress and explain unfinished work across interruptions, infrastructure failures, repeated model failures, and manual repair.

## ADDED Requirements

### Requirement: Persist run identity and attempt history
Sloth SHALL persist project and worktree identity, starting revision, pinned plan and profile identity, task status, attempt counts, active phase, and diagnostic locations. Each editor attempt MUST be recorded before invocation. Restarting or reopening the TUI MUST NOT reset the repair budget.

#### Scenario: Process dies during generation
- **WHEN** Sloth restarts after an editor attempt was recorded but did not finish
- **THEN** it reports an interrupted attempt, retains the consumed attempt, and preserves partial edits

### Requirement: Reconcile durable Git checkpoints
On resume, Sloth SHALL reconcile recorded state with the run's checkpoint commits and worktree before scheduling work. It MUST recognize a checkpoint committed before a state-write interruption without repeating the edit. Unknown commits, unexplained dirty files, or checklist changes MUST pause recovery for inspection.

#### Scenario: Commit succeeds before state is updated
- **WHEN** a verified task commit exists but the run record still marks that task as checking
- **THEN** Sloth validates the matching run, task, and plan identity and recovers the completed checkpoint without another model call

#### Scenario: Checklist was edited manually
- **WHEN** an unfinished task is checked off without a matching checkpoint or reviewed starting status
- **THEN** Sloth refuses to infer task completion and reports the discrepancy

### Requirement: Bound repair and infrastructure retries
Sloth SHALL enforce explicit per-attempt deadlines, a default maximum of three editor attempts per task, and bounded endpoint reconnects. Infrastructure preflight failures MUST NOT consume editor attempts. A started editor attempt SHALL count even if interrupted; ambiguous in-flight requests MUST NOT be silently replayed.

#### Scenario: Endpoint is unavailable before editing
- **WHEN** the endpoint cannot be reached during bounded preflight reconnects
- **THEN** Sloth pauses with an infrastructure error without spending a task attempt

#### Scenario: Repair budget is exhausted
- **WHEN** the third editor attempt fails
- **THEN** Sloth pauses the run with the retained diff, failure logs, and exhausted budget visible

### Requirement: Detect repeated lack of progress
Sloth SHALL distinguish available evidence for editor-format errors, failed checks, deadline expiration, output truncation, and endpoint failures. Repeated identical failure evidence with an unchanged editable diff MUST stop automatic repair early. Missing backend evidence MUST be reported as unknown rather than inferred.

#### Scenario: Identical repair repeats
- **WHEN** two consecutive attempts leave the same editable content and the same normalized failure
- **THEN** Sloth pauses for manual help before launching another identical attempt

#### Scenario: Generation returns reasoning without a usable edit
- **WHEN** the backend or editor reports output-budget exhaustion and no usable edit was produced
- **THEN** Sloth records a budget failure rather than task completion
- **AND** it does not silently increase the budget or change models

### Requirement: Support deliberate interruption
Sloth SHALL support pausing after the current task, stopping the active attempt, and an optional run duration that prevents new tasks from starting after its deadline. A task already started at the run deadline SHALL finish within its own attempt limits. Stopping MUST terminate owned child processes and preserve the worktree, logs, checkpoints, and external inference server.

#### Scenario: User requests a boundary pause
- **WHEN** the user requests pause during an active task
- **THEN** Sloth finishes or fails that task within its existing budgets and starts no later task

#### Scenario: User stops generation
- **WHEN** the user requests immediate stop
- **THEN** Sloth stops its editor and owned helpers, records the interruption, and retains the current work

### Requirement: Revalidate manual repairs
After OpenCode or a user modifies an unfinished task, Sloth SHALL inspect changed paths and rerun that task's independent check before checkpointing or scheduling dependents. A manually repaired task SHALL be recorded with manual attribution. Changed pinned planning inputs, verifiers, or unexpected commits MUST require explicit reconciliation instead of automatic continuation.

#### Scenario: User fixes the task in OpenCode
- **WHEN** OpenCode returns with only approved task files changed and no unexpected commit
- **THEN** Sloth can verify and checkpoint the manual repair without another editor call, even if the model retry budget was exhausted

#### Scenario: User commits an unrelated change during handoff
- **WHEN** the worktree's HEAD no longer matches the recorded run chain
- **THEN** Sloth pauses and explains the unexpected history instead of resetting or adopting it
