# Spec Delta

## Purpose

Make slow local inference settings explicit and qualify actual editing compatibility before those settings are trusted for unattended work.

## ADDED Requirements

### Requirement: Select an explicit local inference profile
A profile SHALL identify a loopback API endpoint, expected model ID, context and output budgets, Aider edit format, attempt deadline, and any supported reasoning settings. Sloth MUST verify the selected model identity, record the effective profile with each run, and reject invalid settings without silently selecting another model or provider.

#### Scenario: Loaded model differs from selection
- **WHEN** the endpoint reports a different model than the selected profile expects
- **THEN** Sloth blocks autonomous start and identifies the mismatch

#### Scenario: Profile requests unsupported reasoning controls
- **WHEN** a reasoning setting has no verified mapping for the selected backend
- **THEN** Sloth rejects that setting with an actionable compatibility message

### Requirement: Keep model lifecycle independent
Sloth SHALL connect to an independently running inference server and reuse it across task attempts. Resetting task context, stopping an editor, exiting OpenCode, or closing Sloth MUST NOT reload or terminate that server. Sloth MUST NOT download or delete model weights as part of a coding run.

#### Scenario: Context resets
- **WHEN** Sloth starts a fresh Aider conversation for a new task
- **THEN** it reuses the configured endpoint without restarting its model process

### Requirement: Check environment and context capacity
Preflight SHALL check required executables, working isolation, endpoint availability, writable run storage, configured deadlines, and task context capacity with output reserve. Sloth MUST fail closed when a task cannot fit, preserving requirements and project instructions rather than silently dropping them. Resource estimates MUST identify their basis and uncertainty.

#### Scenario: Task exceeds the configured context
- **WHEN** the selected files, instructions, task text, bounded feedback, and output reserve exceed the profile's context allowance
- **THEN** Sloth identifies the oversized inputs and requests a smaller reviewed task package before model invocation

#### Scenario: Sandbox prerequisite is unavailable
- **WHEN** required isolation cannot be started successfully
- **THEN** Sloth reports that prerequisite and prevents unattended execution

### Requirement: Qualify profiles with a disposable coding exercise
Before unattended use, a profile SHALL have a recorded passing exercise using real Aider and the selected endpoint in a disposable Git repository. The exercise MUST verify an initial edit, independent feedback, a successful repair, checkpoint creation, and completed-task resume. Any forced intermediate rejection MUST be predeclared and labeled synthetic. Profile changes SHALL invalidate prior qualification.

#### Scenario: New profile is unqualified
- **WHEN** a user selects a profile with no passing qualification for its effective settings and tool versions
- **THEN** Sloth offers qualification and blocks unattended task execution until it passes

#### Scenario: Profile settings change
- **WHEN** the model ID, endpoint, budgets, reasoning settings, edit format, or relevant tool version changes
- **THEN** Sloth requires a new qualification result

### Requirement: Report measured outcomes with honest limits
Qualification and run reports SHALL record verification outcomes, elapsed phase times, attempt counts, and available token metrics. Sloth MUST distinguish unavailable telemetry from measured values and MUST NOT present passing a small exercise as evidence of general model correctness.

#### Scenario: Fast generation produces incorrect behavior
- **WHEN** a model produces an edit quickly but fails its independent acceptance check
- **THEN** Sloth records a failed task outcome alongside its measured speed

#### Scenario: Backend omits prefill timing
- **WHEN** the backend supplies only total request duration
- **THEN** Sloth records total duration and leaves prefill and decode breakdowns unavailable

### Requirement: Configure OpenCode without changing global defaults
For the supported OpenCode version, Sloth SHALL provide a run-scoped local-provider configuration and select the intended model when launching OpenCode. It MUST preserve the user's global configuration and credentials, avoid silent hosted-provider fallback, and report that Aider qualification does not establish OpenCode tool-calling compatibility.

#### Scenario: Interactive profile is launched
- **WHEN** the user selects OpenCode with a local Sloth profile
- **THEN** OpenCode receives that profile's endpoint and model selection without rewriting global provider settings

#### Scenario: Local model cannot use OpenCode tools
- **WHEN** the selected model or endpoint cannot complete OpenCode's required tool interactions
- **THEN** Sloth reports that compatibility limitation and preserves the selected provider instead of switching to a hosted model
