# Local model profiles

Add profiles to the Sloth configuration. Each is explicit about its served model,
context/output budgets, supported edit format, and per-attempt deadline:

```json
{
  "profiles": {
    "local": {
      "endpoint": "http://127.0.0.1:8765/v1",
      "model": "exact-ID-from-v1-models",
      "context": 16384,
      "output": 2048,
      "edit_format": "diff",
      "timeout": 1800
    }
  }
}
```

The optional boolean `thinking` maps to BigMoeOnEdge's
`chat_template_kwargs.enable_thinking`; qualify that setting against the actual
server before use. Other reasoning controls are unsupported. A profile has to fit
the context the server actually loaded; changing the JSON cannot enlarge it.
The initial OpenCode integration rejects `thinking` overrides because that client
mapping is unverified; select an interactive profile without that field.

Only explicit loopback IP addresses and HTTP are supported. Sloth bypasses ambient
HTTP proxies and rejects redirects. The served model must match exactly. Engine
processes and weights remain under your control, separate from Sloth's lifecycle.

Preflight checks tools, user-namespace/overlay isolation, writable storage, model
identity, served context when reported, and prior profile qualification. The
16 MiB free-space check is only a minimal metadata/log reserve, not a prediction
of your project's build or model memory needs. Set hardware/service limits after
measuring your own machine; laptop benchmark limits are not universal defaults.

Autonomous requests pass through a single-attempt Unix-socket relay. It checks the
actual text chat request, model identity, output reserve, and context budget before
generation. The endpoint must provide loaded-model input counting, or chat-template
rendering plus tokenization; unavailable counting blocks execution. Sloth makes no
unverified character/token estimate. The relay permits one generation per attempt
and records available usage and finish reason, without inventing missing metrics.

## Qualify before unattended execution

Run `sloth qualify NAME` (or press `k` with a profile selected). Sloth creates a
fixed synthetic OpenSpec/Git fixture in its state home and runs real Aider against
the selected endpoint without requiring an earlier qualification. The first edit
must produce `first`; the protected checker deliberately rejects that stage and
requests `done`. Sloth requires the successful repair, a checkpoint, and completed
resume without another edit before recording a pass. Jumping straight to `done`
does not exercise the required repair path and does not qualify the profile.

The exercise's proposal and review record identify it as a built-in synthetic
fixture, not a generated or supposedly smarter-reviewed user project. Its retained
worktree, logs, and result make the claim inspectable. Passing this small exercise
does not establish general model quality or OpenCode tool-calling compatibility.

Qualification is bound to the effective endpoint/model/budgets/reasoning settings,
served context and available engine/model-path identity, and installed Aider,
OpenSpec, Git, and bubblewrap executable paths and versions. Changes invalidate the
record. Replacing weights under the same path, model ID, context, and engine build
can remain undetectable; explicitly requalify after such a replacement.

Qualification records and run summaries report verified task outcomes, attempts,
editor/check/request durations, response counts, and whatever token usage was
actually returned. Missing usage or prefill/decode breakdowns are JSON `null`, not
zero or guessed throughput. Raw supplied backend timings are retained separately.
A fast edit failing an independent check remains a failure.
