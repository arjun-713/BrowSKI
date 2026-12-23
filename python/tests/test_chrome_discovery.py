"""Chrome discovery shared by the engines and doctor."""

from __future__ import annotations

from pathlib import Path

import pytest

from browser_agent.engines import browser_use_runtime as runtime


def _executable(path: Path) -> Path:
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o700)
    return path


def test_discovery_order_and_linux_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    application = tmp_path / "Google Chrome"
    monkeypatch.setattr(runtime, "_MACOS_CHROME", application)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("CHROME_PATH", str(tmp_path / "missing"))
    assert runtime.find_chrome() is None
    assert runtime.default_chrome_path() == "/usr/bin/google-chrome"

    _executable(application)
    assert runtime.find_chrome() == str(application)

    (tmp_path / "bin").mkdir()
    on_path = _executable(tmp_path / "bin" / "google-chrome")
    assert runtime.find_chrome() == str(on_path)

    explicit = _executable(tmp_path / "custom")
    monkeypatch.setenv("CHROME_PATH", str(explicit))
    assert runtime.default_chrome_path() == str(explicit)
