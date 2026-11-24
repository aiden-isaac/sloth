## ADDED Requirements

### Requirement: Availability-aware assignment
The coordinator SHALL dispatch ready tasks only to available workers meeting their capability floor.

#### Scenario: A worker goes offline
- **WHEN** an active worker disconnects or an operator takes it offline
- **THEN** its assignment becomes eligible for a qualified replacement and its stale result cannot advance the project

#### Scenario: A task has a prerequisite
- **WHEN** a prerequisite has yet to pass acceptance
- **THEN** the dependent task waits until the accepted commit is available

### Requirement: Project planning
The coordinator SHALL route a new project brief to the subscription planner and persist a validated OpenSpec change in Git.

#### Scenario: A planning decision needs the owner
- **WHEN** the planner returns a question
- **THEN** the dashboard accepts an answer and resumes planning with the updated brief

### Requirement: Checked integration
The coordinator SHALL verify a task against the current integrated project before recording completion.

#### Scenario: Concurrent tasks finish
- **WHEN** another task changes the project during acceptance
- **THEN** the coordinator checks the candidate again on the updated base
