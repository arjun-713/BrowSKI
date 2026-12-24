# BROWSKI

[![CI](https://github.com/arjun-713/BrowSKI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/arjun-713/BrowSKI/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An open-source browser agent that works in your own Chrome. Type a task in the side
panel; BROWSKI clicks, types and reads until it is done, then checks the result before
calling it verified.

> "Answer all 30 questions in this form, submit it and tell me the score."

That task takes 25–30 seconds on our [30-question test form](examples/challenge-form/README.md),
with 22 of 22 scored questions right ([measurements](docs/architecture/migration-status.md)).

**Status:** pre-release. It handles real tasks, but it is not production-ready, and results on
unfamiliar sites vary.

## What it can do

- **Browse and act:** search, click, type, scroll, and work across tabs with your logins.
- **Forms:** read every question first, answer them together, and check each answer on the page.
- **Files:** read PDFs, images and documents, upload them, and collect files from pages.
- **Research:** visit up to 25 pages in one step, and count, total and compare what it finds.
- **Long tasks:** keep going for up to two hours by default, and wait out provider outages.
- **Later checks:** "check this in ten minutes" or "every hour until it is ready", while Chrome
  is open.

It does not solve CAPTCHAs or control apps outside Chrome.

## How it works

```text
Chrome side panel  (TypeScript, React)
        │  Native Messaging
Local service      (Python)
        ├── General engine: Browser Use + OpenAI ── your Chrome tabs, through a local relay
        └── Fast engine:    Laya on your CPU ────── a separate task browser
        │
Independent check of the result
```

1. You send a task from the tab you are on.
2. The agent reads the page's structure and picks the next action.
3. Code carries out the action and checks what changed on the page.
4. A separate check compares the outcome with your request. Only then is it marked **Verified**.

| Engine                | Model                   | Good for                                   | Cost                |
| --------------------- | ----------------------- | ------------------------------------------ | ------------------- |
| **General** (default) | OpenAI `gpt-6-luna`     | Open-ended tasks in your own tabs          | Your OpenAI credits |
| **Fast**              | Laya, local             | Following links, simple quoted form fields | Free                |
| **Legacy**            | OpenAI, Rust, LangGraph | Rollback only                              | Your OpenAI credits |

BROWSKI never switches to a paid model on its own. Fast can also use Jev, a hosted provider that
has not been tested live.

## Quick start

You need Linux x86_64 or a Mac with Apple silicon, plus Chrome,
[uv](https://docs.astral.sh/uv/), stable Rust and Node.js 22 or newer.

**1. Build it**

```sh
git clone https://github.com/arjun-713/BrowSKI.git
cd BrowSKI
./scripts/install.sh
uv sync --project python --extra dev --extra engines --extra laya-cpu
```

**2. Add your OpenAI key.** Put `OPENAI_API_KEY=...` in a file named `.env` in this folder, then
make it private. You can also add the key later in the panel's Settings.

```sh
chmod 600 .env
```

**3. Load the extension.** Open `chrome://extensions`, turn on Developer mode, choose **Load
unpacked** and select `extension/.output/chrome-mv3`. Copy the extension ID it shows.

**4. Connect Chrome to BROWSKI.** For Chromium or a custom Chrome profile, see the
[install guide](docs/user/install.md).

```sh
uv run --project python --no-sync browski-install-native-host \
  --browser chrome \
  --extension-id <extension-id> \
  --host-executable "$PWD/python/.venv/bin/browski-native-host"
```

**5. Start it.** Restart Chrome, run the service, then open the BROWSKI side panel.

```sh
uv run --project python --no-sync browski serve
```

To use the free Fast engine, download its model once (about 644 MB) and choose Fast in Settings:

```sh
uv run --project python --no-sync browski prepare-laya --directory "$PWD/.browser-data/laya-browser-v19s"
```

If something does not work, run `browski doctor` the same way or see
[troubleshooting](docs/user/troubleshooting.md).

## Safety and privacy

- **It asks first** before paying, sending or posting, deleting, changing account or security
  settings, uploading a file, or entering a password or card.
- **You stay in control.** Chrome shows a bar while BROWSKI works. Pause or stop at any time.
- **It sees only its own tabs:** the one you start from and those the task opens. The
  connection blocks access to cookie stores and saved site data.
- **What leaves your computer:** General sends your task and page content to OpenAI. Fast with Laya
  runs the model locally.
- **Your key** stays in your system keyring or the private `.env` file, never in tasks or logs.

More in [privacy](docs/user/privacy.md) and [security](SECURITY.md).

## Tech stack

| Part            | Built with                                               |
| --------------- | -------------------------------------------------------- |
| Agent, service  | Python 3.12, Browser Use, Pydantic, Typer                |
| Models          | OpenAI `gpt-6-luna`; Laya on PyTorch (CPU)               |
| Extension       | TypeScript, React, WXT, Manifest V3                      |
| Browser control | Chrome DevTools Protocol                                 |
| Legacy core     | Rust, PyO3, LangGraph                                    |
| Quality         | pytest, Vitest, Playwright, Pyright strict, Ruff, Clippy |

## Project layout

| Folder        | Contents                                          |
| ------------- | ------------------------------------------------- |
| `python/`     | Agent engines, local service, command line        |
| `extension/`  | Chrome side panel and tab connection              |
| `crates/`     | Rust core for the Legacy engine                   |
| `benchmarks/` | Test suites and reports                           |
| `examples/`   | Practice website, 30-question form, small scripts |
| `docs/`       | Guides, architecture and design decisions         |
| `scripts/`    | Install and release scripts                       |

## Development

Run these after the quick start. `UV_NO_SYNC=1` keeps the engine packages installed.

```sh
UV_NO_SYNC=1 make lint
UV_NO_SYNC=1 make test
npm run check --prefix extension
```

[CONTRIBUTING.md](CONTRIBUTING.md) covers browser tests and pull requests. Coding agents must read
[AGENTS.md](AGENTS.md) first. The main measure is how many tasks are completed correctly, and
improvements need [measurements](docs/benchmarks/evaluation-plan.md).

**Known gaps:** on macOS, the Legacy engine does not reliably replace existing text or choose
dropdown options.

## Documentation

- **Using it:** [install](docs/user/install.md) · [settings](docs/user/configuration.md) ·
  [extension](docs/user/extension.md) · [debugging](docs/user/debugging.md)
- **How it is built:** [architecture](ARCHITECTURE_PLAN.md) · [decisions](docs/decisions/) ·
  [current status](docs/architecture/migration-status.md)
- **What changed and what is next:** [changelog](CHANGELOG.md) ·
  [roadmap](docs/development/roadmap.md)

## License

[MIT](LICENSE)
