# Versioning and compatibility

We want future extensions/SDKs to depend on stable interfaces. Three
versioned surfaces:

## 1. Rust/Python binding API (`browser_agent._core`)

- Version: crate `browser-agent-python` `CARGO_PKG_VERSION`, exposed as
  `_core.__version__` / `core_version()`.
- Patch (0.1.x): additive, backwards-compatible additions.
- Minor/major or any breaking change: ADR + migration notes + coordinated
  update of Rust types, Pydantic mirror, bindings, and tests (never one side
  alone). See `AGENTS.md` §11.

## 2. Serialized contracts

- `SemanticSnapshot.schema_version` (currently 1) and
  `TraceEvent.schema_version` / `TRACE_SCHEMA_VERSION` (currently 1).
- Consumers must ignore unknown fields and reject unknown major versions
  with a clear error (lenient readers, explicit versions).
- Any field removal, rename, or semantic change bumps the schema version and
  requires migration notes here; non-trivial migrations require an ADR.
- Additive Python-only working-memory fields in encrypted LangGraph
  checkpoints do not change the Rust/Python browser binding or
  `SemanticSnapshot` version. Optional reasoning output fields remain
  backward-compatible when omitted. [ADR-017](../decisions/ADR-017-explicit-cross-tab-text-transfer.md)
  documents the provenance and finite-action rules for explicit page-text
  transfers.

## 3. Trace schema

- Trace events are append-only JSON; old readers skip unknown `kind`
  values. New `kind` strings need no version bump, but new _required_
  fields do.

## Extension-runtime bridge

Native Messaging protocol v1 uses the envelope fields `protocolVersion`,
`type`, `eventId`, and `payload` in both directions. Every message has a fresh
UUID `eventId`; the runtime rejects duplicate IDs within a bounded connection
window. Extension 0.1.7 adds an outbound `sequence` field: a positive,
strictly increasing JavaScript safe integer. Its presence in `extension.hello`
selects sequenced mode for that connection; subsequent messages must keep the
same mode. The runtime rejects old sequence numbers even after their UUIDs
leave the bounded cache, permitting long sessions without an unbounded replay
set. Invalid messages never advance the sequence. The counter can continue
across reconnects; each authenticated connection establishes its own baseline.

Legacy senders without `sequence` remain supported with their original
4,096-message lifetime limit. Upgrade the runtime and reload extension 0.1.7
together to use long sessions. Older runtimes reject the additive field;
this is a coordinated v0.x upgrade. [ADR-021](../decisions/ADR-021-sequenced-extension-sessions.md)
records the compatibility and replay policy.

CDP command correlation uses `payload.commandId`, while the internal
Rust/backend protocol uses a separate integer `requestId`.

The shared [hello fixture](../../tests/fixtures/extension/hello.v1.json) is
checked by the TypeScript sender and Python validator tests. The real Chromium
E2E test covers framed Native Messaging, authentication, capability negotiation,
and attached-tab observation without mocking extension APIs.

## Backward compatibility expectations

- v0.x: best effort; breaking changes allowed only with an ADR, migration
  notes, and a minor version bump.
- v1.x (future): binding API and schema v1 frozen; breaking changes ride
  major versions with a deprecation window.

## BROWSKI 2.0 product envelopes (extension 0.2.0)

[ADR-023](../decisions/ADR-023-product-engine-selection.md) coordinates extension
0.2.0 with the matching host. Protocol-v1 framing, sequence/replay validation and
Rust binding/snapshot schemas stay unchanged. This is a coordinated v0.x product
upgrade; older hosts reject the new settings fields rather than authorizing them.

Settings add `engine`, `fastProvider`, `textProvider`, `allowPaidApi`, `textModel`,
`layaCheckpoint`, and `jevEndpoint`. Files without them get Fast/Laya, text disabled
and paid permission false. Existing four-field settings updates preserve engine
configuration. Changes are refused during active tasks and apply to the next run.

Task submissions may add `startUrl` and caller-owned `verification: {url, heading}`.
Managed sessions identify `engine`, `provider`, and `browserMode: "managed"`; they
control an isolated profile, not the source tab or its authentication. Results add
`partially_completed`, `blocked`, and `cancelled` alongside the legacy outcomes.
Only a completed independently checked engine result maps to `verified_success`.
Terminal timeline events are retained in the bounded service snapshot for replay.

## Fast decision contract v2

[ADR-024](../decisions/ADR-024-fast-candidate-destinations.md) versions the
candidate-destination addition as `browski.fast.v2`. Old strict Candidate readers
would reject the additional field, so writers explicitly emit v2 requests and
normalized decisions. Current readers upgrade known v1 saved requests, filling
missing destinations with empty strings; unknown versions are rejected. No
model training, Native Messaging or Rust/PyO3 schema migration is required.

`Candidate.href` is bounded destination context for both providers, with query
and fragment removed. Freshness hashing additionally covers the complete resolved
href privately, so an href-only change invalidates the old decision. Credentials
and malformed/non-HTTP URLs never become navigation candidates. Saved v1 inputs
remain useful for provider comparison but cannot reconstruct absent destinations.

## Attached files and planned checks (extension 0.4.6)

[ADR-034](../decisions/ADR-034-attachments-and-planned-checks.md) adds messages within
protocol v1: `runtime.attachment.chunk`, `runtime.check.cancel` and `runtime.checks.updated`,
optional `attachments` on submit, `checks` in the snapshot, `check` in a result and `background`
in `relay.open`. Existing fields keep their meaning. An older extension or host rejects the new
messages, so update both together. `checks.json` is private to the runtime: an unreadable file is
ignored, and its plans are lost rather than guessed.

[ADR-035](../decisions/ADR-035-files-from-pages.md) adds `files` and `upload_host` to a stored check.
Both are optional, so older plans load. A runtime from before this change cannot read plans that
have them. The extension protocol is unchanged.

## Visible cursor (extension 0.4.7)

The runtime may send the relay command `Browski.showPointer` with `backendNodeId` or a viewport
`box`, and `press`. The extension answers it itself and never forwards it to Chrome. It is
decoration: an older extension, or a browser without the relay, reports an unknown command and the
runtime ignores that.
