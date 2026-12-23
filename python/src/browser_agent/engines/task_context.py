"""What the caller supplies with one task besides its text."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TaskContext:
    # Files the user attached. The caller owns and deletes them.
    attachments: tuple[Path, ...] = ()
