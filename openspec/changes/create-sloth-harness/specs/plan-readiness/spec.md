# Spec Delta

## Purpose

Ensure autonomous work begins only from a complete, explicitly reviewed OpenSpec implementation package with executable task contracts.

## ADDED Requirements

### Requirement: Resolve and validate the selected change
Sloth SHALL resolve the selected project's OpenSpec root through the installed CLI and require a supported, implementation-ready change. Missing roots, unsupported workflows, missing required artifacts, and validation failures MUST prevent autonomous execution with actionable diagnostics.

#### Scenario: Planning is incomplete
- **WHEN** a selected change has a proposal but lacks required specifications or tasks
- **THEN** Sloth identifies the missing artifacts and makes no editing-model request
- **AND** it does not initialize OpenSpec or generate the missing plan

#### Scenario: Supported change is ready
- **WHEN** a repo-local spec-driven change has all required planning artifacts and passes validation
- **THEN** Sloth continues to execution-contract and environment checks

### Requirement: Record review by a smarter model
The execution package MUST include an explicit human attestation identifying the smarter planning model and who reviewed the package for implementation. Sloth SHALL display and record that attestation, refuse an absent attestation, and describe it as a supplied claim rather than verified model provenance.

#### Scenario: Review is absent
- **WHEN** valid planning files lack the required planning-review record
- **THEN** Sloth refuses autonomous execution and directs the user to finish review with a smarter model

#### Scenario: Review is supplied
- **WHEN** the package identifies its planning model and reviewer
- **THEN** Sloth displays those values and binds them to the run's recorded planning revision

### Requirement: Require complete task contracts
Each numbered task MUST have exactly one execution-contract entry containing editable paths, read-only context paths, nonempty behavioral acceptance criteria, and a verification argv. Tasks SHALL execute in checklist order, with all earlier tasks treated as prerequisites. Ambiguous IDs, unmatched entries, invalid fields, and unsafe paths MUST fail preflight.

#### Scenario: Mapping does not match tasks
- **WHEN** a task ID is duplicated, unnumbered, absent from the contract, or present only in the contract
- **THEN** Sloth reports the mismatch before starting an editor

#### Scenario: Task accesses protected files
- **WHEN** an editable path escapes the project, traverses a symlink, or overlaps planning, Git metadata, run state, or independent verifier inputs
- **THEN** Sloth rejects the contract without creating that path

#### Scenario: Task needs unsupported structural edits
- **WHEN** a contract requires file deletion, directory moves, or symlink creation beyond the first release's regular-file editing support
- **THEN** Sloth reports the unsupported operation before editing rather than attempting a partial task

### Requirement: Separate baseline health from task acceptance
The execution package MUST define a repository baseline check and a final integration check. Sloth SHALL require the baseline check to pass before editing. A task's acceptance check MUST NOT be required to pass before its implementation.

#### Scenario: Repository baseline is broken
- **WHEN** the baseline command fails before the first task
- **THEN** Sloth records the failure and blocks editing without charging an editor attempt

#### Scenario: A new behavior is not implemented yet
- **WHEN** the baseline passes and an unfinished task's acceptance check would fail
- **THEN** that expected acceptance failure does not block implementing the task

### Requirement: Pin planning inputs across a run
Sloth SHALL record the starting commit, reviewed artifacts, execution contract, and verifier inputs. It MUST detect changes to those pinned inputs before scheduling further work or resuming. Harness-recorded checklist completion SHALL be permitted; other plan changes MUST require a new reviewed run.

#### Scenario: Plan changes while paused
- **WHEN** a user changes acceptance criteria, a verifier, or a task title after the run starts
- **THEN** Sloth refuses to continue the existing run and explains which pinned input changed

#### Scenario: Sloth completes a task
- **WHEN** Sloth commits a verified checkbox update without altering the task's identity or requirements
- **THEN** that update does not invalidate the pinned plan
