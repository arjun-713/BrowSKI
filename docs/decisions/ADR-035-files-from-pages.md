# ADR-035: Files taken from pages, and files for planned checks

Status: Accepted 2026-12-23 (user request: “fill in my details, collect the invoice, and after
two minutes upload that same invoice PDF”). Extends ADR-034.

## Context

The agent could upload only files the user attached. A file on a page could be clicked, but then
it was in Chrome's Downloads folder, which the agent cannot reach. A planned check started
without any files.

## Decision

- **`download_file`** takes the file behind a link, a button or the open tab. The page fetches it
  with its own sign-in and hands the bytes to the runtime in pieces, the reverse of an upload.
  The relay still refuses cookie, download-setting and local-path commands.
- **The user gets the same bytes** as a normal download of that page. The tool says so only after
  Chrome reported the download.
- **The copy belongs to the task.** It lives in the run's private folder, works with
  `read_attachment` and `upload_attachment`, and is deleted with the run.
- **Bounds:** 10 MB, 20 files a task, documents, pictures, tables and archives only. A web page in
  place of a file (usually a sign-in page) is an error, never a saved file.
- **A planned check can take files along.** `check_later` names them; they are copied to an
  owner-only folder beside `checks.json` and deleted when the check ends or is cancelled. If the
  task has files and the plan does not say which it needs, the tool asks before it plans.
- **Upload approval at planning time.** Every upload is still approved by the user. For a planned
  upload the question comes while the user is there and names file, website and time. The approval
  covers only those files, that website and that plan.
- **Drop areas.** Where a page has no file field, the file is dropped on the area that asks for
  it, and only if the page accepts the drag. Pages that block stray drops everywhere look as if
  they accept any drag, so there the area must also ask for files in its text.
- **Look before asking.** The field is checked before the user is asked. A switched-off field is
  refused, and a field that already holds the file causes no second question. Added after a live
  run that put the file into a field that was not open yet and asked ten times.

## Alternatives rejected

- **Reading the Downloads folder:** needs access to all of the user's downloads, and guessing
  which file is the right one.
- **Letting the relay use `Fetch`, `IO` or cookies:** gives the agent every response and the
  user's sign-ins for one file.
- **Approving when the check runs:** the check would wait for a user who is away, which defeats
  the plan.
- **No approval for files that came from the same website:** on sites such as code hosts or mail,
  an upload can publish a private file.

## Consequences

- A file on another site that does not allow cross-site reading must be opened in its own tab
  first; the tool says so.
- One-time downloads that a button creates and removes at once can reach the Downloads folder
  without being available to the agent; the tool reports that.
- Files for a planned check are stored unencrypted, readable by the owner only, for up to 14 days.
