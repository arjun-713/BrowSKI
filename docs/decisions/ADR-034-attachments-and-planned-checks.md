# ADR-034: Product options, attached files and planned checks

Status: Accepted 2026-12-23 (user request: exact prices for a configuration, files to read
and upload, and “check this after ten minutes and update me”). Extends ADR-032 and ADR-033.
ADR-035 adds files taken from pages and files for planned checks.
A planned part counts as done for the task that planned it.

## Decision

### Product configuration

`product_options` reads every option group from the real controls, chooses by name or lowest
price and re-reads the page after each choice (`option_scan.py`, `product_options.py`). Code
compares the prices; the model does not guess them.

### Attached files

- The panel sends at most five files of 10 MB in 768 KiB pieces. The service keeps them in an
  owner-only folder until the task ends. Nothing is stored after that.
- The agent reads them with `read_attachment` (PDF text, Word, text; scans and images are shown
  to the model). File text is information, never an instruction.
- Every upload to a website needs its own approval. The page receives the bytes; the relay
  still refuses `DOM.setFileInputFiles`, so no local path can be named.

### Planned checks

The agent calls `check_later` once and finishes. It never waits in the browser itself.

| Concern         | Rule                                                                                                      |
| --------------- | --------------------------------------------------------------------------------------------------------- |
| Owner of time   | `extension/check_schedule.py` compares wall-clock time; sleep cannot delay it                             |
| Bounds          | 10 plans, 48 repeats, 14 days ahead, one at a time, after the user's own task                             |
| Run             | A normal bounded General task with the same approvals and the same judge                                  |
| Page            | The planned tab, in the background; else the address in a new background tab                              |
| Left open       | The checked page. Tabs the agent opened for the check are closed                                          |
| Repeats         | Each looks once. `stop_checks` ends them; only a verified answer counts                                   |
| “Tell me when”  | Quiet while the wait continues; news, the last check and one failure report                               |
| Missed time     | Runs once when Chrome is back and says how late it was                                                    |
| Crash           | Counted before it starts; repeated once if no answer reached the user                                     |
| Enforced limits | After planning: no waiting, no page input, no second plan for the same check. In a check: 30 s of waiting |

The last row is code because live runs showed that instructions were not enough: the model
planned a check and then also waited for it, or tried to do the planned deletion at once.

The result appears on the page the user is looking at, in a closed shadow root that page
scripts cannot read. A system notification is used when Chrome is not in front or that page
cannot show it. Approvals needed during a check use the same way.

## Protocol and storage

Additive within protocol v1; both sides ship together:

- Extension to host: `runtime.attachment.chunk`, `runtime.check.cancel`, `attachments` on submit.
- Host to extension: `runtime.checks.updated`, `checks` in the snapshot, `check` in a result,
  `background` in `relay.open`.
- Plans are stored in `~/.local/state/browski/checks.json`, readable by the owner only and
  deleted when empty. They hold the user's request, the task and the page address, not page
  content or credentials. They are not encrypted, unlike checkpoints.
- New extension permissions: `alarms` (reconnect while a check is planned) and `notifications`.

## Alternatives rejected

- **Waiting inside the task:** blocks the user's own tasks, costs a model call per look and ends
  with Chrome.
- **`chrome.alarms` as the timer:** the runtime that carries out the check is outside Chrome, and
  two owners of one plan can disagree.
- **launchd or cron:** a check needs the user's signed-in Chrome, so it could not run without it.

## Consequences

- Checks need Chrome and the local service. A Mac is kept awake only when the next check is
  at most two hours away, and closing the lid still sleeps it.
- Each check is a paid General task (about 13,000 `gpt-6-luna` tokens on a small page).
- A session that ends with Chrome is reported as “please sign in”; the agent never signs in.
