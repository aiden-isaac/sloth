# Hosted fleet

Open http://127.0.0.1:8879 on the laptop. The SSH user service forwards this address to the coordinator on Jarlaxle and forwards the laptop Ollama API in the opposite direction. The dashboard username is `sloth`. Retrieve the password with `ssh jarlaxle 'cat ~/.local/share/sloth-fleet/password'`. The Cloudflare connectors on Artemis and Athrogate use `http://100.76.10.127:8879` as their origin. The Tailscale listener accepts connections from their configured IPs. Keep HTTPS enabled at the public hostname.

Enter a project slug and brief. The subscription planner uses the installed OpenSpec artifact templates, can ask clarification questions, and writes a dependency-ordered plan. Inspect the integrated Git history under `~/.local/share/sloth-fleet/projects/<slug>` on Jarlaxle. Each hosted project starts with a new repository. The existing terminal workflow handles previously reviewed changes.

The service probes configured model IDs and CLI login status every ten seconds. The laptop uses floor 1, Jarlaxle floor 2, and the subscription floor 3. These are configured operational rankings. Subscription planning and implementation use Codex with gpt-6.2-sol and high reasoning effort. Subscription-only tasks wait while Codex is unavailable. Inference errors trigger a two-minute provider cooldown. Login and model discovery alone cannot establish remaining quota or successful inference.

Set a lane to **drain** to finish its task, **offline** to revoke it, or **enabled** to resume. A manual assignment pins the task until you select **automatic**. Concurrent tasks require satisfied dependencies and disjoint edit/read scopes. Generation runs from an immutable base. Acceptance runs on the latest integrated revision inside a network-isolated Podman container with a read-only project mount. The configured image determines which check commands are available. Tasks currently produce complete UTF-8 text files.

On restart, Git supplies the authoritative accepted tasks. Unaccepted work can be reissued. Failed check worktrees remain in the projects directory under `.attempts` for inspection. Service logs are available with `journalctl --user -u sloth-fleet` on Jarlaxle. Laptop units are `sloth-fleet-link` and `sloth-laptop-model`. Stopping the latter releases the model process and its GPU allocations.

Deployment unit files and the endpoint configuration are under `deploy/`. The server reads `config.json` and `password` in its fleet home. Endpoint API keys stay in their existing host-side key files.
