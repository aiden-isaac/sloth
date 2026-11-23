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
