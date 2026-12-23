# Configuration

The CLI accepts a TOML configuration file with `--config`. The shipped
defaults are in `python/src/browser_agent/cli/default.toml`; copy that file to
a user-owned location before editing it.

## Current engines and defaults

General is the default. It runs the official Browser Use Agent with `gpt-6-luna` in
your own Chrome tabs, and each task uses your OpenAI credits. Keep the other required
sections from the packaged TOML when copying it; this excerpt is not a complete file:

```toml
[agent]
orchestrator = "langgraph" # Legacy compatibility field; new engines bypass that graph
engine = "general"         # general, fast, legacy
fast_provider = "laya"     # laya or optional hosted jev
text_provider = "openai"   # openai or disabled
allow_paid_api = true      # false blocks every paid call
text_model = "gpt-6-luna"
laya_checkpoint = ".browser-data/laya-browser-v19s"
```

General needs `text_provider = "openai"`, `allow_paid_api = true`, an OpenAI key and
standard privacy mode. For tasks without any paid call, choose `engine = "fast"`: local
Laya follows links and fills approved quoted values in a separate task browser. Laya
cannot write text or plan an open-ended task. A missing key or permission stops the
task with an explanation; nothing falls back to another provider.

### Long tasks

These optional `[agent]` keys bound one General task. The defaults suit long work.

| Key                             | Default | Allowed   | Meaning                                         |
| ------------------------------- | ------- | --------- | ----------------------------------------------- |
| `general_max_steps`             | 200     | to 1000   | Agent steps, over all rounds                    |
| `general_max_calls`             | 600     | to 3000   | Hosted model calls: the upper bound on spending |
| `general_timeout_seconds`       | 7200    | to 43200  | Working time; waiting for you is not counted    |
| `general_approval_wait_seconds` | 1800    | 30–14400  | How long a risky action waits for your answer   |
| `general_local_navigation`      | true    | on or off | Let local Laya choose between similar links     |

A rejected answer gets at most two more rounds with the reviewer's reason. A provider
outage is waited out with growing pauses before the task stops. On macOS, BROWSKI keeps
the computer awake while a task runs; closing the lid can still suspend it. See
[ADR-033](../decisions/ADR-033-long-running-general-tasks.md).

Laya is used only when several links could match. It loads on its first decision: 5–6 s
on an M-series Mac, and up to 45 s measured under heavy load. Later decisions take about
0.1 s.

### Keys and other providers

Set `OPENAI_API_KEY` or `BROWSKI_OPENAI_API_KEY` in the runtime environment or in an
owner-only `.env` file at the project root, or use the extension's OS-keyring form.
Never put keys in TOML, task text or logs. Doctor reports whether a key is present,
without showing it or calling a provider.

Jev needs `fast_provider = "jev"`, paid permission, standard privacy mode and
`TYPESAFE_API_KEY`. Live Jev is not yet validated.

Settings changes apply to the next task and are refused during one. Privacy-first and
offline block hosted inference, but do not turn page loading into an air-gapped
browser. Debug capture is opt-in under `[debug]`; [debugging](debugging.md) documents
its bounds, redaction and replay behavior.

## Planned checks

There is nothing to configure. Ask in the panel: “check this after ten minutes and update me”,
“every hour, up to 8 times” or “tell me when the parcel is out for delivery”. Checks use the
General engine and its paid model, one short task per check.

They run while Chrome and `browski serve` are running. If Chrome was closed at that time, the
check runs when you open it again and says how late it is. Plans are stored in
`~/.local/state/browski/checks.json`, readable only by you, and removed once they have run.
Cancel a check in the panel under **Later**. At most 10 checks, 48 repeats and 14 days ahead.

A check can take files along: “collect the invoice and upload it here in two minutes”. You approve
that upload once, when it is planned. The files wait in `~/.local/state/browski/checks-files`,
readable only by you, and are deleted when the check ends or is cancelled.

To try all of this safely, start the [practice site](../../examples/practice-site/README.md).

## Legacy-only settings

Choose `agent.engine = "legacy"` explicitly to use the retained Rust/LangGraph/Luna
route. Its paid reasoner and optional vision also require paid permission.
`reasoning.effort`, `decision.mode`, `decision.shadow_telemetry`, `[vision]` and
`[browser_code]` belong to that route. Legacy Laya remains a non-executing shadow;
this is distinct from the new executable CPU Fast provider. High-risk Legacy
actions still require approval. Broader forms, source-to-field transfer and encrypted
checkpoints remain Legacy features until migrated and validated.

Settings changes are validated by the local runtime, written atomically to the
selected TOML file with owner-only file permissions, and apply to the next task.
The panel cannot change them while a task is active. With an explicit `--config`
or `BROWSKI_CONFIG`, that file is updated. Otherwise, extension changes use
`$XDG_CONFIG_HOME/browski/config.toml`, or `~/.config/browski/config.toml` when
`XDG_CONFIG_HOME` is unset. Once created, that file becomes the effective user
configuration. Settings updates do not make provider requests.
If the current CLI configuration disables trace detail (`traces.level = "off"`),
the panel reports that state and asks you to select `standard` or `detailed` in
the CLI configuration before using its settings controls.

`browski serve` starts the authenticated Native Messaging runtime. It accepts
an optional `--config` TOML file and `--database` checkpoint path. Connect the
extension. General works in your current tab, Fast opens its own browser, and only
Legacy needs an attached tab. Browser-driven software
tests and the complete local demo use deterministic provider fixtures. Limited
live Luna fixture tasks are measured in the
[repair smoke report](../development/live-agent-repair-2026-10-12.md); public-site
reliability remains unverified.

The Legacy shadow Laya endpoint defaults to `http://127.0.0.1:8001`. Configure another
endpoint in `[decision].laya_endpoint` if needed. It remains shadow-only and
does not delay Luna's executable decision.

Trusted website names for user-requested shopping tasks are configured locally:

```toml
[navigation.site_aliases]
amazon = "https://www.amazon.in/"
flipkart = "https://www.flipkart.com/"
apple = "https://www.apple.com/in/shop/"
```

This optional section replaces the default mappings when supplied. Destinations
must be credential-free HTTP(S) URLs without queries or fragments. Naming a
site authorizes navigation only in a browsing/shopping instruction; page text
cannot add destinations. These aliases make tabs available to Luna, but do not
guarantee retailer availability, account access, or successful product filtering.

Configuration is still evolving. The extension edits the engine settings listed
above, the API key through the OS keyring, and the local Native Messaging
auto-connect preference. Privacy-first processing remains incomplete and is
not a complete end-to-end privacy guarantee. Review
[privacy modes](privacy.md) before using sensitive page data.
