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
