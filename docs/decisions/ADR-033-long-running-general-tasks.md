# ADR-033: Long-running General tasks and local page visits

Status: Accepted 2026-12-23 (user request: long tasks must finish; use Laya on the
Mac to depend less on OpenAI; stay on `gpt-6-luna`). Extends ADR-032.

## Evidence that forced the change

Six live tasks through `run_general` with `gpt-6-luna` in an isolated headless Chrome
completed 3 of 6. One rejected answer was exactly right (10 of 10 books and prices
checked against the site). Causes found in the logs and code:

- The judge never saw page text the agent had read, and upstream cuts its trajectory at
  40,000 characters, so correct values looked untraceable.
- One rejected or failed answer ended the task; nothing used the judge's finding.
- One provider failure after two quick SDK retries ended the task.
- Past 30 history items, older steps were dropped without a summary.
- Approvals expired after 60 s and that wait counted against the step and task limits.
- Approvals were bound to the whole page, so any live update invalidated them, and
  pages above 1,000,000 characters could never be approved.
- An answer over 4,000 characters was cut; an idle Mac could sleep mid-task.

## Decision

One task is a bounded series of Browser Use runs over the same agent and browser
(`general_run.py`):

| Concern           | Rule                                                                      |
| ----------------- | ------------------------------------------------------------------------- |
| Budget            | 200 steps, 600 model calls, 2 h active time (max 1,000 / 3,000 / 12 h)    |
| Active time       | Waiting for approval or while paused is not charged (`task_clock.py`)     |
| Review            | At most 2 extra rounds with the judge's finding or the agent's own gaps   |
| Repeated failures | At most 2 rounds asking for a different approach                          |
| Provider outage   | Waits 5, 15, 45, 120, 300 s; bad key or no quota stops at once            |
| Nearly spent      | One done-only step reports what was found                                 |
| Approval          | 30 min; bound to address, document, form values and the control's section |
| Declined approval | Never followed by another round                                           |

Evidence is collected from the browser by code (`evidence.py`): each number in the
answer is traced to an observed page and given to the judge. It is bounded, stays in
memory and ends with the task.

Four General tools reduce hosted calls and errors. The last three work on the kept text
of every opened page, never on the browser or the model's memory:

- `visit_pages` goes through up to 25 links or addresses in one hosted decision, and
  with `all_pages` through every following page of each list (at most 80 pages and about
  90 s a step). An unambiguous name match is used directly; otherwise local Laya picks
  the link. Every click and navigation still passes the normal policy, approval and
  repeat checks. The tool works without Laya installed.
- `tabulate_pages` (`page_table.py`) builds one row per page or paginated list, with
  column sums, and marks lists that were not opened to the end.
- `recall_pages` finds a text again with its context and counts the lines naming it.
- `rank_values` sorts, filters, counts and totals values on opened pages by code. A
  live run had reported £58.64 as a category maximum and the judge agreed; the site's
  maximum was £58.75. The judge now requires a code ranking for such claims.

Laya is not used to write text, plan or judge: it only ranks given candidates. Its
confidence was about 0.9 for right and wrong choices alike, so it is not used as proof.
Laya runs on the CPU: 0.7–0.8 s a decision; the GPU was about 0.2 s faster but needed
3.6 s to warm up.

A 50-category task forced the last two. The model read each page once, lost the figures
when older steps were summarized, reopened the same pages four times and gave up. Pages
of one list are always taken together (`page_lists.py`): a live answer counted 7 of 10
quotes, and was judged correct, because the agent had searched addresses containing
"/page/" while the first page of that list is "/". Matches outside the scope are now
reported to the agent and the judge.

## Alternatives considered

- **Laya as the whole agent.** It cannot author text or plan; see ADR-032.
- **A local generative model.** Not permitted by the user (2026-10-18).
- **A larger hosted model.** Rejected by the user for cost.
- **Resuming after a service restart.** Not included; a restart still ends the task.

## Consequences

`EngineResult` gains optional `input_tokens`, `output_tokens` and `local_decisions`, and
answers may be 20,000 characters (panel protocol mirrored). New configuration keys:
`general_approval_wait_seconds` and `general_local_navigation`; old files stay valid.
Fast and Legacy are unchanged. A long task can cost more than before, up to its call
budget. Completion of arbitrary tasks is not guaranteed; results are measured, not
assumed.
