# Spec Delta

## Purpose

Turn reviewed tasks into independently verified changes while bounding model context, isolating writes, and preserving reviewable Git history.

## ADDED Requirements

### Requirement: Isolate a change on its own branch
Sloth SHALL execute against a dedicated worktree and change-specific review branch created from the selected committed revision. It MUST preserve the user's original checkout, refuse conflicting branch or worktree ownership, and prevent concurrent autonomous writers to the same run.

#### Scenario: Start with unrelated local edits
- **WHEN** the original checkout contains uncommitted files and the user selects its committed HEAD
- **THEN** Sloth explains that only committed inputs will be used and preserves those local edits
- **AND** execution uses a separate worktree

#### Scenario: Another runner owns the worktree
- **WHEN** a second process attempts to execute the same run
- **THEN** Sloth refuses a second writer without altering the first process's state

### Requirement: Reset context at each task and attempt
Sloth SHALL start a fresh Aider conversation for every task attempt, supplying only the selected files, applicable project instructions, relevant requirements, acceptance criteria, and bounded failure feedback. It MUST NOT restore prior chat history or load an unrestricted repository map. Retries SHALL see current partial edits.

#### Scenario: Move to the next task
- **WHEN** a task is verified and the next task starts
- **THEN** its prompt contains its own task context and current files without the previous task's conversation
- **AND** the existing inference server remains running

#### Scenario: Repair a failed task
- **WHEN** an attempt fails its acceptance check and has retry budget remaining
- **THEN** a fresh attempt receives current editable files and bounded diagnostic feedback

### Requirement: Enforce process isolation
Autonomous editor writes SHALL persist only to approved editable paths. The editor MUST NOT access host credentials, Git controls, verifier inputs for modification, or arbitrary network destinations. Verification SHALL run in a separate offline scratch environment. Missing isolation prerequisites MUST block execution rather than enable an unrestricted fallback.

#### Scenario: Editor attempts an unauthorized write
- **WHEN** the editor tries to persist a change to a verifier or a file outside its editable set
- **THEN** that write cannot modify the persistent worktree

#### Scenario: Verification produces temporary files
- **WHEN** a verifier writes build outputs or modifies a source file in its scratch view
- **THEN** those writes do not alter persistent task files or the user's checkout

### Requirement: Commit only independently verified tasks
Sloth SHALL run the trusted acceptance argv after a successful editor invocation and mark a task complete only when its independent check succeeds. The verified code, checkbox update, task identity, profile identity, and attempt number MUST form one checkpoint commit. Sloth MUST NOT treat an editor's success message as verification.

#### Scenario: Plausible code fails an edge case
- **WHEN** the editor reports success but an independent check rejects non-adjacent duplicate handling
- **THEN** Sloth records the failed check without marking or committing the task as complete

#### Scenario: Task passes
- **WHEN** the editor exits successfully, the allowed diff is valid, and the acceptance check exits zero
- **THEN** Sloth creates one checkpoint commit containing the allowed changes and its checklist update

### Requirement: Stop dependent work and verify integration
Sloth SHALL schedule tasks in prerequisite order, stop after an unresolved task failure, and run the final integration check after all selected tasks are verified. Integration failure MUST leave checkpoints intact and report that the change is not ready. Sloth MUST NOT merge, push, or archive changes automatically.

#### Scenario: A prerequisite cannot be completed
- **WHEN** a task exhausts its repair budget
- **THEN** later tasks remain unstarted and Sloth presents the failure for manual intervention

#### Scenario: Final integration fails
- **WHEN** all task checks pass but the final integration command fails
- **THEN** Sloth preserves the branch and records an integration failure without reporting overall success

#### Scenario: Final integration succeeds
- **WHEN** all task checkpoints and the final integration check succeed
- **THEN** Sloth reports the review branch, comparison base, verified tasks, and check results for human integration
