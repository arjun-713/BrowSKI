# Changelog

This file records user-visible changes. BROWSKI is currently preparing version
`0.1.0`; no public release has been published.

## 0.1.0 — Unreleased

- General tasks can run for hours: larger bounded budgets, up to two correction
  rounds after a rejected answer, provider-outage back-off, 30-minute approvals and
  no idle sleep on macOS (ADR-033).
- One model call can now visit up to 25 pages or whole paginated lists, with local Laya
  choosing between similar links. Tables, counts, totals and highest/lowest values come
  from the kept page text by code instead of the model's memory.
- General configures products exactly: it reads every option group from the real
  controls, chooses by name or lowest price, checks each choice on the page and reports
  the price shown for that configuration.
- Attach up to five files (PDFs, images, Word and text files, 10 MB each) to a General task.
  The agent reads them, and uploads one to a website only after you approve that upload.
- Ask for something later or repeatedly (“check this in ten minutes and update me”, “every
  hour until it is ready”). The check runs in the background while Chrome is open, and the
  result appears on the page you are on, or as a notification. Planned checks are listed in
  the side panel and can be cancelled there (ADR-034, extension 0.4.6). Chrome asks for the
  new notification permission.
- The agent can collect a file from a page (invoice, ticket, report). It goes to your Downloads
  folder, and the agent can read it or upload it again. A planned check can take files along:
  you approve the later upload once, when it is planned (ADR-035).
- Uploads also work on pages that only accept files by drag and drop. You are not asked about an
  upload that the page cannot take yet, or about a file that its field already holds.
- Long forms, surveys and quizzes are answered in one go: the agent reads every question first,
  answers them together, checks each answer on the page and only then presses the form's button
  (ADR-036). `examples/challenge-form` is a 30-question Google Form to try it on.
- Forms start and finish sooner: the agent reads the form before its first decision, fills in each
  answer as soon as the model has written it, and opens the score right after sending. The answer
  is shown while it is still being checked, marked “Not checked yet” (ADR-037, extension 0.4.9).
- `examples/practice-site` is a small booking website for trying forms, invoices, uploads and
  planned checks by hand.
- See the agent's own mouse and keyboard: an orange pointer glides to what it uses, a
  fitted outline marks that element, and a small label shows the text and keys it types.
  Passwords appear as dots. Your own mouse and keyboard stay yours (extension 0.4.7).
- Fixed: the agent could see the on-page Stop key among the page's buttons.
- Fixed: a tab that a page opened could stay `about:blank` for the agent when its address
  arrived while BROWSKI or Browser Use was still adding the tab (extension 0.4.8).
- The extension has its own icon.
- Side panel 0.4.3: the answer leads when a task ends, answers render as real
  Markdown, long logs are counted and timed correctly, results survive closing the
  panel, and the toolbar icon flags approvals and finished tasks.
- Fixed approvals that the panel disabled after one minute while the agent still
  waited, and answers over 4,000 characters that disconnected the panel.
- Added macOS support to the source installer, native host and doctor.
- Added a WXT/React Manifest V3 side panel with task controls, structured
  action traces, settings and explicit high-risk confirmations.
- Added authenticated Native Messaging and a bounded owned-tab debugger proxy
  that uses the existing Rust semantic browser engine.
- Added opt-in viewport vision and isolated semantic-data JavaScript
  transforms. Live page code, host I/O and unrestricted shell remain unavailable.
- Added optional privacy modes, local credential management, authenticated
  checkpoint encryption, source-bound explicit text transfers and local run
  counters.
- Added pre-dispatch observation checks and cancellation cleanup for lost
  browser sessions and stopped graph decisions.
- Added the Linux source installer and real packaged-Chromium software
  acceptance tests, including a multi-step form and supporting-tab demo.
- Added local release preparation for the locked Rust workspace, configured
  Python wheel, and production Chrome extension directory and archive.
- Added SHA-256 manifests for local release artifacts and a generated dependency
  license metadata inventory.
- Added a release checklist covering build, install, browser acceptance,
  dependency review, and platform evidence.

Luna is the active decision provider, Laya is shadow-only and Jev is disabled.
Browser acceptance uses deterministic provider fixtures. Live Luna task
quality, broad agent reliability and large-scale benchmarks remain unverified.
Supported scopes and platforms are governed by the README and architecture plan.
