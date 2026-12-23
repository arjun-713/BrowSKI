# ADR-037: Answers go in while the model still writes

Status: Accepted 2026-12-24 (user request: the start of a form, and everything after Submit, felt
slow).

## Context

A 30-question form (ADR-036) took 35 to 38 s. The first answer appeared after 12 to 15 s, because
the agent first decided to read the form and then wrote all 30 answers before one was set. After
Submit it needed a decision to open the score and another to report it. The independent check then
ran before the user saw anything.

## Decision

- **The form is read before the first decision.** When the task is about a form and the page has at
  least three questions, code runs the reading half of `fill_form` first. It takes no model call.
- **The model's reply is read as a stream.** `form_ahead.py` finds each finished answer in the
  partial reply and gives it to the same `FormFiller` at once. The complete `fill_form` action stays
  authoritative: it checks every answer again, corrects what differs, and alone may press the
  form's button. A reply that breaks off is an error, as before; it never presses anything.
- **`afterwards`** names the control to press on the page that follows the form's button, such as
  “View score”. It is an ordinary click under the action policy, only when exactly one control has
  that name.
- **The answer is shown before the verdict**, marked “Not checked yet”, without a stamp. The panel
  gets it as an optional `answer` on the timeline event `Checking the answer`. The result, its
  status and the stamp still come only from the independent check.
- **The check sees what the agent saw.** The judge gets the start of the page as the agent had it
  when it answered. Without that it rejected true statements about names that only assistive
  technology reads (“Final score pending”), and each rejection cost about ten seconds.
- **A check that repeats itself ends.** If the agent gives the same answer after a rejection, it is
  not judged a third time; the task ends as partially completed.
- **Word limits are counted by code.** Models miscount. A limit in the question (“at most 50
  words”) is listed with a lower target, and a longer answer is refused before it is set.

## Alternatives rejected

- **No independent check for forms:** faster by about three seconds, but the stamp would mean
  nothing.
- **Pressing Submit from the stream:** it could send a form whose last answers never arrived.
- **A second, faster model for the check:** another provider setting for little gain.

## Consequences

- Answers may already be in the form when the model's reply fails. The next decision sees them.
- The timeline event has one additional optional field, a compatible change. Older panels ignore it.
