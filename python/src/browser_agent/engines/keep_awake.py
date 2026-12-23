"""Keep an unattended Mac awake while a browser task is running."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager


@contextmanager
def keep_awake() -> Generator[None]:
    """Prevent idle sleep only; the display may still turn off and lock.

    An idle Mac sleeps after minutes, which suspends the task and drops its model and
    browser connections. ``-w`` ends the assertion if this process dies.
    """
    command = shutil.which("caffeinate") if sys.platform == "darwin" else None
    if command is None:
        yield
        return
    process = subprocess.Popen(  # noqa: S603 - fixed system executable, no shell
        [command, "-i", "-w", str(os.getpid())],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        yield
    finally:
        process.terminate()
        process.wait()
