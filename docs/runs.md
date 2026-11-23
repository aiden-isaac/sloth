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

In the dashboard, `a` starts a detached worker, `r` resumes, `v` verifies, `b` asks
for a pause after the current task, and `s` stops owned active processes promptly.
These controls also work while inspecting a diff or log. `q` closes the observer;
it does not terminate a detached runner. Launch errors are retained under
`sloth/launches` in the same state home.

`t` sets an optional scheduling duration in seconds. The CLI equivalent is
`sloth --project PATH run CHANGE --profile NAME --duration 3600`. The current task
can finish within its attempt limits after that duration; no new task is scheduled.
Use `sloth resume RUN --duration 3600` to explicitly grant a new scheduling period.

For host-supervised unattended work, run the same CLI with `systemd-run --user`
and `systemd-inhibit`, choosing your own memory/task limits and sleep policy.
Sloth does not install services or change system-wide sleep settings automatically.

Press `o` on a selected run to hand its worktree to real OpenCode. If a worker is
active, Sloth requests a task-boundary pause and waits while retaining responsive
stop controls. The interactive process holds the same run lock, receives a bounded
task/diff/failure brief, and cannot overlap an autonomous writer. Exiting always
returns to a paused dashboard; verification is explicit. Without a retained run,
`o` opens the selected project directly, even when it has no proposal.

After handoff, `v` / `sloth verify RUN` checks only the next unfinished task's
approved diff and independent acceptance command. A successful repair gets a
manual-attributed checkpoint without another editor request, including when all
three model attempts were spent. If tasks remain, the run stays paused; `r` can
continue them. `resume` also verifies pending manual changes before asking the
model to do more work. Protected changes and unexpected commits require inspection
or a new reviewed run; they are never silently discarded or accepted.
