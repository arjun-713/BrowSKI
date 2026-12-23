# ADR-036: Whole forms in one action

Status: Accepted 2026-12-24 (user request: a 30-question form that needs thinking and typing, to
show how fast the agent is).

## Context

General filled forms like any other page: it saw about one screen, chose up to three clicks or
texts per decision, and looked again. A Google Form with 30 questions took 29 model calls and
172 s, most of it spent deciding where the next question was.

## Decision

- **`fill_form`** lists every question of the page with its number, options, notation and current
  answer, also outside the view. The model then answers all of them in one call.
- **Code reaches the controls and proves each answer.** Options get a real mouse click with the
  visible cursor; the control's own click is the one fallback. Every answer is read back, and all
  of them once more at the end, because a later answer can change or add questions.
- **`then` names the form's button.** It is pressed only when every given answer is in place and no
  required question is empty. The press is an ordinary click under the action policy, so buttons
  such as “Send” or “Place order” still ask the user.
- **Working before the answer.** Where an answer has to be worked out, the model first notes a few
  words of working, so it does not guess. The reasoning setting stays as configured (`low`):
  `medium` for this one decision scored better but took about 3 s longer, and the user chose speed.
- **Numbers belong to a list the model has seen.** Without one, or when those questions are no
  longer on the page, nothing is filled and the current list is returned.
- **Left to the ordinary actions:** passwords and card fields, fields with suggestions, multiple
  lists, files and rich text. Options whose text is a risky action (“Delete …”) too.
- **Bounds:** 100 answers and 120 s an action, one retry per control. The rest is reported by
  number.

## Alternatives rejected

- **More actions per decision:** still limited to the visible part, and later clicks would use an
  old picture of the page.
- **Setting values without mouse and keyboard:** faster, but some sites ignore it and the user
  sees nothing happen.
- **Site-specific code for Google Forms:** helps one site only.

## Consequences

- All answers are chosen before the first is set. A question that appears because of an answer
  needs a second call; the tool reports it as empty.
- Forms inside embedded pages of other sites are not read; the ordinary actions remain for them.
