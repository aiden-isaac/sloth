# Spec Delta

## Purpose

Provide a terminal interface for selecting local projects, supervising autonomous work, and entering the real OpenCode application for interactive work.

## ADDED Requirements

### Requirement: Select project and execution mode
Sloth SHALL provide keyboard-operable project, change, and model-profile selection with distinct autonomous and OpenCode modes. Autonomous execution MUST enforce plan readiness. Direct interactive OpenCode use MUST remain available when the project has no implementation-ready OpenSpec change.

#### Scenario: Project has no proposal
- **WHEN** a user selects a project without a ready OpenSpec change
- **THEN** autonomous start is unavailable with its reason visible
- **AND** the user can still launch OpenCode in that project to work interactively

### Requirement: Display observable progress
The run view SHALL show project, change, branch, current task, verified-task count, phase, attempt budget, elapsed time, last observed activity, and the latest check result. It SHALL provide diff and log inspection. Token rates and inference phases MUST be labeled unavailable unless supplied by measured evidence.

#### Scenario: Slow response has no token telemetry
- **WHEN** an editor request is active and the backend exposes no token progress
- **THEN** Sloth shows elapsed request time and last observed activity without claiming a stall, token rate, or completion percentage

#### Scenario: User inspects a failed check
- **WHEN** the user opens check details for a failed attempt
- **THEN** Sloth displays its command, outcome, duration, and retained diagnostic log

### Requirement: Keep controls responsive and accessible
Sloth SHALL keep pause, stop, and inspection controls responsive while subprocesses run. Status and errors MUST be understandable without color, and keyboard bindings MUST be discoverable. Terminal resize and insufficient screen size MUST preserve run control or offer a usable text fallback.

#### Scenario: Terminal becomes too small
- **WHEN** the terminal is resized below the dashboard's supported dimensions
- **THEN** Sloth shows a compact status or clear resize notice while retaining a working stop control

### Requirement: Launch actual OpenCode
Selecting OpenCode SHALL suspend Sloth's screen and launch the installed OpenCode interactive application with terminal input/output attached and the selected project or worktree as its project directory. Exiting OpenCode MUST restore Sloth's terminal state. Missing OpenCode MUST produce an actionable error without substituting another interface.

#### Scenario: User chooses interactive mode
- **WHEN** OpenCode is installed and the user selects interactive work
- **THEN** the actual OpenCode TUI receives keyboard input in the selected directory
- **AND** exiting it restores Sloth's usable interface

#### Scenario: OpenCode launch fails
- **WHEN** OpenCode is missing or exits with a launch error
- **THEN** Sloth restores its screen and reports the executable or launch failure

### Requirement: Hand off failed work without concurrent writers
An autonomous-to-OpenCode handoff MUST first stop task scheduling and wait for editor and verifier processes to exit. Sloth SHALL prepare a bounded task brief with relevant requirements, the partial diff, failed checks, and attempts already made. Automatic execution MUST remain paused after OpenCode exits until the user requests verification or resume.

#### Scenario: User opens an exhausted task in OpenCode
- **WHEN** a task is paused after repeated failures and the user selects OpenCode
- **THEN** OpenCode opens the same worktree with the task brief available
- **AND** no autonomous writer runs concurrently

#### Scenario: User returns from manual work
- **WHEN** OpenCode exits
- **THEN** Sloth shows the paused run and offers verification of the manual changes before dependent tasks can continue

### Requirement: Separate runner lifetime from the dashboard
An autonomous run SHALL be executable without the interactive dashboard, with logs and persisted state available for later inspection or resume. Closing an observing dashboard MUST NOT silently terminate a separately started runner. Sloth SHALL document how to run unattended through the host's existing service tools.

#### Scenario: Start an unattended run
- **WHEN** the user launches the noninteractive runner through a user service
- **THEN** it executes the same readiness, isolation, verification, and recovery rules as an interactive launch
- **AND** a later Sloth invocation can display its persisted progress
