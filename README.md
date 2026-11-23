# Sloth

A standalone Linux terminal harness for implementing reviewed OpenSpec tasks with
slow local models. Autonomous work uses Aider, independent checks, and separate Git
worktrees. Interactive mode launches the installed OpenCode TUI.

Implementation and verification are tracked in `openspec/changes/create-sloth-harness/tasks.md`.
This repository's change is authoritative; the Kensei copy is a planning reference.

## Install and prerequisites

Python 3.11+, Git, OpenSpec 2.1.1, bubblewrap with user namespaces and overlay
support, GNU timeout, and systemd socket activation/proxy tools are required on
Linux. Aider 0.86.2 is an external executable in its own environment. The initial
interactive integration targets OpenCode 1.17.9. Start a compatible BigMoeOnEdge
server separately on loopback; Sloth does not install engines or manage weights.

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/sloth --help
```

Set executable paths in `~/.config/sloth/config.json` (or `sloth --config FILE`):

```json
{
  "tools": {"aider": "/absolute/path/to/aider", "opencode": "/absolute/path/to/opencode"},
  "profiles": {},
  "runtime_paths": []
}
```

No Kensei or Strata directory layout is required. `runtime_paths` explicitly lists
additional read-only runtime dependencies needed inside the autonomous sandbox.
Use `sloth --project /path/to/git-project` to select a target. Run `python3 -m
unittest discover -s tests -v` for the harness checks as they land.

Autonomous editor writes persist only to the task's declared regular files.
Verification uses a separate offline scratch overlay. Git controls and private
home directories are hidden. Additional `runtime_paths` are explicitly mounted
read-only; provide narrow dependency directories, never a home directory or `/`.

## Dashboard

Run `sloth --project PATH` in a terminal. `p` selects a project, `c` cycles changes,
`m` cycles profiles, and `n` cycles retained runs. `d` inspects the current diff,
`l` opens the latest retained log, arrows/Page Up/Page Down scroll, Escape returns,
and `q` closes the observer. Status uses text labels, works without color, and has
a compact view for small terminals. Missing inference telemetry remains labeled
unavailable rather than turning elapsed time into an invented progress estimate.

`o` gives the terminal to the installed OpenCode 1.17.9 application and restores
Sloth when it exits. A local profile is required; a ready proposal and Aider
qualification are not. OpenCode receives temporary Sloth provider settings with
only the selected local provider enabled. Its writable configuration home is
temporary because this release auto-adds schema metadata; your global settings
stay untouched. Project OpenCode config overrides are disabled for this scoped
launch. OpenCode's own interactive tools and permission system apply; the
autonomous editor sandbox does not extend to that user-controlled session.

## First run with a local model

The example profile matches the Qwen3-Coder-30B Q4_K_M model tested on this laptop.
Start your separately installed engine with the first GGUF shard or model file:

```sh
export BMOE_SERVER=/absolute/path/to/bmoe-server
export SLOTH_GGUF=/absolute/path/to/Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf
"$BMOE_SERVER" --host 127.0.0.1 --port 8876 --chat-only --auto -m "$SLOTH_GGUF" -c 16384
```

After it finishes loading, in another terminal:

```sh
.venv/bin/sloth --config examples/local-coder30.json qualify local-coder30
.venv/bin/sloth --project /path/to/your/project --config examples/local-coder30.json
```

Use `curl http://127.0.0.1:8876/v1/models` to confirm the exact served ID. Edit the
example if your endpoint or model differs. OpenCode's prompt and tool definitions
need a larger window than the tiny Aider exercise; use at least the measured 16k
context for this tested combination. The example does not resize a running server.

Prepare the project's reviewed OpenSpec package as described in
[the planner handoff](docs/planning.md), then select `a` in the dashboard or run:

```sh
.venv/bin/sloth --project /path/to/your/project --config examples/local-coder30.json run CHANGE --profile local-coder30
```

See [profiles](docs/profiles.md) for qualification limits and [runs](docs/runs.md)
for pause, stop, resume, manual repair, and review. Dependencies and tokenizer
artifacts must be prepared before an offline session; Aider's tokenizer cache is
kept separately under Sloth's state home. The harness never downloads model weights.

