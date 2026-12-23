"""What the caller supplies with one task besides its text."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from browser_agent.engines.later_checks import CheckLater, CheckRun


@dataclass(frozen=True)
class TaskContext:
    # Files the user attached, or that a planned check brought along. The caller deletes them.
    attachments: tuple[Path, ...] = ()
    # Stores a later check and returns the confirmation; None where nothing can run later.
    check_later: CheckLater | None = None
    # Set when this task is itself a planned check. It cannot plan further ones.
    check: CheckRun | None = None
