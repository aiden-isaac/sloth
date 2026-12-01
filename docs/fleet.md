# Hosted fleet

Open http://127.0.0.1:8879 on the laptop. The SSH user service forwards this address to the coordinator on Jarlaxle and forwards the laptop Ollama API in the opposite direction. The dashboard username is `sloth`. Retrieve the password with `ssh jarlaxle 'cat ~/.local/share/sloth-fleet/password'`. The Cloudflare connectors on Artemis and Athrogate use `http://100.76.10.127:8879` as their origin. The Tailscale listener accepts connections from their configured IPs. Keep HTTPS enabled at the public hostname.

Enter a project slug and brief. Sol first writes an exploration. Refresh the dashboard to read it and select **Generate proposal** when ready. Sol uses the reviewed exploration and OpenSpec templates to draft the proposal, design, specification and task list. Review these and the execution manifest, then select **Approve proposal and start queue**. Both review gates survive restarts. Editing the proposal or task definition requires fresh approval. Sol can also ask clarification questions during planning. Inspect the integrated Git history under `~/.local/share/sloth-fleet/projects/<slug>` on Jarlaxle. Each hosted project starts with a new repository. The existing terminal workflow handles previously reviewed changes.

The service probes configured model IDs and CLI login status every ten seconds. The laptop uses floor 1, Jarlaxle floor 2, and the subscription floor 3. These are configured operational rankings. Subscription planning and implementation use Codex with gpt-6.2-sol and high reasoning effort. Subscription-only tasks wait while Codex is unavailable. Inference errors trigger a two-minute provider cooldown. Login and model discovery alone cannot establish remaining quota or successful inference.

Set a lane to **drain** to finish its task, **offline** to revoke it, or **enabled** to resume. A manual assignment pins the task until you select **automatic**. Concurrent tasks require satisfied dependencies and disjoint edit/read scopes. Generation runs from an immutable base. Acceptance runs on the latest integrated revision inside a network-isolated Podman container with a read-only project mount. The configured image determines which check commands are available. Tasks currently produce complete UTF-8 text files.

On restart, Git supplies the authoritative accepted tasks. Unaccepted work can be reissued. Failed check worktrees remain in the projects directory under `.attempts` for inspection. Service logs are available with `journalctl --user -u sloth-fleet` on Jarlaxle. Laptop units are `sloth-fleet-link` and `sloth-laptop-model`. Stopping the latter releases the model process and its GPU allocations.

## Laptop availability gate

The laptop lane answers its model probe only part of the time, so a reachable endpoint alone must not pull work onto a machine you are actively using. The coordinator gates the laptop lane on an explicit availability signal in addition to the ten-second endpoint probe. The signal is a flag file `laptop.available` in the fleet home. While the flag is absent the coordinator treats the lane as unavailable for new work and never claims a task for it, even when the endpoint answers. Any task already running keeps going under the normal drain rules; the gate only blocks fresh dispatch. The dashboard shows `availability off` next to a withdrawn lane. Only the laptop lane is gated; Jarlaxle and the subscription stay always available.

The laptop pushes the flag over the existing SSH link rather than exposing a new service: `deploy/sloth-laptop-available` runs `ssh jarlaxle` to create or remove the flag in the coordinator fleet home, reusing the same connection as `sloth-fleet-link`. Toggling **on** also starts the model unit and toggling **off** stops it to release the GPU; set `SLOTH_MANAGE_UNIT=0` to leave the unit alone, or override `SLOTH_HOST`, `SLOTH_FLAG` and `SLOTH_MODEL_UNIT` as needed. Install the script on the laptop (for example `install -m755 deploy/sloth-laptop-available ~/.local/bin/`) and bind a Hyprland key to flip it:

```
bind = SUPER SHIFT, A, exec, ~/.local/bin/sloth-laptop-available toggle
```

Use `sloth-laptop-available on` or `off` for an explicit state. A desktop notification and stdout line report the resulting state.

Deployment unit files and the endpoint configuration are under `deploy/`. The server reads `config.json` and `password` in its fleet home. Endpoint API keys stay in their existing host-side key files.

To import an existing project, place a clean trusted clone under `~/.local/share/sloth-fleet/imports/<lowercase-slug>` on Jarlaxle. Choose its repository and OpenSpec change in **Import existing project**. Sloth clones the committed checkout into its project store and prepares dispatch metadata on a dedicated `sloth/<slug>` branch. The dashboard shows the original checklist alongside proposed worker capability, dependencies, file scopes, acceptance commands and evidence for each unchecked ID. **Approve dispatch** releases eligible tasks. The fleet stores dispatch metadata in `.fleet-dispatch.json` and marks the original checklist after acceptance. Fleet control filenames must be available, and the source checklist must use unique numbered task IDs. Upstream pushes are manual.
