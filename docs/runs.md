# Run ownership and recovery

Each run has a distinct `sloth/CHANGE/RUN-ID` review branch and linked worktree.
State and logs live under `$XDG_STATE_HOME/sloth/runs` (normally
`~/.local/state/sloth/runs`), namespaced by the canonical target-project path.
Records are atomically replaced with restrictive permissions; a nonblocking lock
permits one writer, including manual OpenCode handoffs, per run.

The selected starting revision is committed HEAD. Planning files, verifier inputs,
and immutable context must be committed. Unrelated local source edits remain in
your original checkout and are not included in the autonomous worktree. Sloth
never deletes a colliding branch or worktree to make a run fit.

Keep the printed full run-directory path for later `sloth resume RUN` or
`sloth verify RUN`. Git checkpoints are completion evidence; logs are diagnostics.
Preserve the directory when inspecting a failed run. Nothing is automatically
merged, pushed, archived, or deleted.

Editor attempts are recorded before invocation and remain consumed after an
interruption. Three attempts is the per-task maximum; identical repeated failures
with unchanged content pause earlier. Endpoint checks before a new invocation have
a separate three-probe bound and do not consume an editor attempt. Ambiguous
in-flight failures, explicit deadline expiry, and refused requests pause for
inspection rather than silently repeating a costly request. Failure classification
is limited to observed evidence; unknown editor failures remain labeled unknown.

Before committing, Sloth saves the intended parent, tree, task, and provenance.
A restart can recognize that exact commit if the final state write was interrupted.
Interrupted checks and known precommit staging are reverified without another model
call. Unknown commits, index entries, plan changes, and unexplained checklist edits
pause for inspection; Sloth does not reset or silently adopt them. `resume` also
rechecks the current profile, installed tools, server identity, and qualification.

After task checkpoints, a separate final integration check determines readiness.
A failure keeps the branch intact and is reported in `summary.json`; it never
turns into a successful run merely because every checkbox is checked. For a
transient failure, `sloth verify RUN` reruns integration without an inference
request or extra task commit. Each integration check retains its own numbered log.
Review `git diff BASE...BRANCH` using the comparison base and branch in the summary.
