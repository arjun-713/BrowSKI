"""Working-time budgets that exclude time spent waiting for the user."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager


class TaskClock:
    """Bound a task and each step by active time.

    Approval cards and Pause wait on a person. Charging that wait to the task would
    end long unattended work for a reason the agent cannot influence.
    """

    def __init__(self, budget_seconds: float, *, now: Callable[[], float] = time.monotonic) -> None:
        self._budget = budget_seconds
        self._now = now
        self._started = now()
        self._waited = 0.0
        self._wait_started: float | None = None
        self._step: asyncio.Timeout | None = None

    @property
    def active_seconds(self) -> float:
        current_wait = 0.0 if self._wait_started is None else self._now() - self._wait_started
        return self._now() - self._started - self._waited - current_wait

    @property
    def remaining(self) -> float:
        return max(0.0, self._budget - self.active_seconds)

    @contextmanager
    def waiting(self) -> Generator[None]:
        """Suspend the task budget and the current step limit while a person decides."""
        if self._wait_started is not None:
            yield
            return
        self._wait_started = self._now()
        step = self._step
        step_remaining: float | None = None
        if step is not None and (deadline := step.when()) is not None:
            step_remaining = deadline - asyncio.get_running_loop().time()
            step.reschedule(None)
        try:
            yield
        finally:
            self._waited += self._now() - self._wait_started
            self._wait_started = None
            if step is not None and step is self._step and step_remaining is not None:
                step.reschedule(asyncio.get_running_loop().time() + step_remaining)

    @asynccontextmanager
    async def step_limit(self, seconds: float) -> AsyncGenerator[None]:
        """Raise TimeoutError once one step has worked for longer than ``seconds``."""
        async with asyncio.timeout(seconds) as step:
            self._step = step
            try:
                yield
            finally:
                self._step = None
