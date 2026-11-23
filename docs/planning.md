# Planner handoff

Autonomous execution initially supports repo-local OpenSpec `spec-driven` changes.
Use a smarter model to prepare the proposal, relevant specifications, design when
required, numbered tasks, and independent executable checks. Review and commit the
package before starting Sloth. Sloth neither writes missing planning nor verifies
that a claimed planning model was actually used.

Commit `runner.json` beside `tasks.md`:

```json
{
  "version": 1,
  "planning_review": {"planner_model": "your stronger planner", "reviewed_by": "your name"},
  "verify_files": ["verification/check.py"],
  "baseline_check": ["python3", "verification/check.py", "baseline"],
  "final_check": ["python3", "verification/check.py", "integration"],
  "tasks": {
    "1.1": {
      "edit": ["src/example.py"],
      "read": ["openspec/changes/example/specs/example/spec.md"],
      "acceptance": "Remove repeated values anywhere in the input, preserving first occurrence order. Handle empty input and [1, 2, 1].",
      "check": ["python3", "verification/check.py", "task-1.1"]
    }
  }
}
```

Use exactly one entry per numbered checkbox (`- [ ] 1.1 Task title`). Order tasks
by prerequisite. List check scripts and trusted helper/fixture inputs in
`verify_files`; these cannot be edited by any task. Prepare their runtime
dependencies before starting. `edit` lists exact regular files, including files
that do not exist yet. Deletion, directory moves, and symlink operations are
unsupported. Read-only files must already exist. Applicable ancestor/scoped
`AGENTS.md` instructions are included automatically and remain protected.
Editable files cannot be hard-linked to another path, because a write would also
change that other name outside the declared edit set.

The baseline checks existing repository health. Task acceptance is allowed to fail
until its behavior is implemented. Never make the new behavior's initially failing
test part of the baseline. The final check exercises the integrated result.

Sloth pins planning, verifier, and immutable context inputs. Checkpoint checkbox
updates are permitted; revised requirements, task titles, instructions, or checks
require a new reviewed run. Code that an earlier task changes and a later task
reads is refreshed from the verified worktree rather than frozen as old context.
