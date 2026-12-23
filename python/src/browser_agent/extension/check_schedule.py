"""Planned checks: stored owner-only, started when due, one at a time.

Wall-clock time decides, not a long sleep, because a sleeping computer stops timers.
An occurrence is counted before it starts, so a crash can never repeat it endlessly.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from browser_agent.engines.keep_awake import keep_awake
from browser_agent.engines.later_checks import (
    MAX_REPEATS,
    CheckLimitError,
    CheckRequest,
    CheckRun,
)

logger = logging.getLogger(__name__)

MAX_CHECKS = 10
_POLL_SECONDS = 5.0
_BUSY_POLL_SECONDS = 1.0
# A Mac left alone sleeps after minutes, which would delay a check the user waits for.
_STAY_AWAKE = timedelta(hours=2)
_SAME_TIME = timedelta(minutes=2)


class ScheduledCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    check_id: str = Field(min_length=1, max_length=64)
    title: str = Field(default="", max_length=60)
    task: str = Field(min_length=1, max_length=1_500)
    user_request: str = Field(max_length=4_000)
    until: str = Field(default="", max_length=300)
    requested_at: AwareDatetime
    due: AwareDatetime
    every_minutes: int | None = Field(default=None, ge=1)
    times: int = Field(ge=1, le=MAX_REPEATS)
    started: int = Field(default=0, ge=0)
    retried: bool = False
    # The latest occurrence found no confirmed answer, and the user was told.
    failing: bool = False
    page_url: str = Field(default="", max_length=4_096)
    # Names in this check's own folder, and the website the user allowed them to go to.
    files: list[str] = Field(default_factory=list, max_length=5)
    upload_host: str = Field(default="", max_length=255)
    # Chrome's tab number; only valid until Chrome restarts, so the address is kept too.
    tab_id: int | None = None

    @property
    def label(self) -> str:
        return self.title or self.task[:160]


class CheckStore:
    """A small owner-only JSON file, replaced as a whole, and one folder of files per check."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._files = path.with_name(f"{path.stem}-files")

    def keep_files(self, check_id: str, files: tuple[Path, ...]) -> None:
        """Copy a check's files, so that they outlive the task that planned it."""
        if not files:
            return
        folder = self._files / check_id
        self._files.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.mkdir(mode=0o700, exist_ok=True)
        for file in files:
            copy = folder / file.name
            copy.touch(mode=0o600)
            shutil.copyfile(file, copy)

    def files_of(self, check: ScheduledCheck) -> tuple[Path, ...]:
        paths = (self._files / check.check_id / name for name in check.files)
        return tuple(path for path in paths if path.is_file())

    def remove_other_files(self, wanted: set[str]) -> None:
        """Delete the files of every check that is over."""
        if not self._files.is_dir():
            return
        for folder in self._files.iterdir():
            if folder.name not in wanted:
                shutil.rmtree(folder, ignore_errors=True)

    def load(self) -> list[ScheduledCheck]:
        try:
            values = json.loads(self._path.read_text(encoding="utf-8"))
            return [ScheduledCheck.model_validate(value) for value in values][:MAX_CHECKS]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError, ValidationError) as error:
            logger.warning("Planned checks were unreadable", extra={"error": type(error).__name__})
            return []

    def save(self, checks: list[ScheduledCheck]) -> None:
        if not checks:
            self._path.unlink(missing_ok=True)
            return
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".new")
        temporary.unlink(missing_ok=True)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump([check.model_dump(mode="json") for check in checks], file)
        temporary.replace(self._path)


class CheckScheduler:
    """Owns the plan and its timer; the service supplies how a check is carried out."""

    def __init__(
        self,
        path: Path,
        *,
        ready: Callable[[], bool],
        run: Callable[[ScheduledCheck, CheckRun], Awaitable[bool]],
        changed: Callable[[], Awaitable[None]],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        poll_seconds: float = _POLL_SECONDS,
    ) -> None:
        self._store = CheckStore(path)
        self._ready = ready
        self._run = run
        self._changed = changed
        self._now = now
        self._poll_seconds = poll_seconds
        self._checks: list[ScheduledCheck] = []
        self._running: tuple[ScheduledCheck, CheckRun] | None = None
        self._waiting = False
        self._wake = asyncio.Event()
        self._timer: asyncio.Task[None] | None = None
        self._awake: AbstractContextManager[None] | None = None

    def start(self) -> None:
        self._checks = self._store.load()
        self._store.remove_other_files({check.check_id for check in self._checks})
        self._timer = asyncio.create_task(self._loop(), name="browski-planned-checks")

    async def close(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
            await asyncio.gather(timer, return_exceptions=True)
        self._stay_awake(False)

    async def add(
        self, request: CheckRequest, *, user_request: str, tab_id: int | None
    ) -> ScheduledCheck:
        for known in self._checks:
            # A repeated tool call must not plan the same check twice.
            if known.task == request.task and abs(known.due - request.due) < _SAME_TIME:
                return known
        if len(self._checks) >= MAX_CHECKS:
            raise CheckLimitError(
                f"{MAX_CHECKS} checks are already planned. The user can cancel some in the "
                "side panel."
            )
        check = ScheduledCheck(
            check_id=str(uuid.uuid4()),
            title=request.title,
            task=request.task,
            user_request=user_request[:4_000],
            until=request.until,
            requested_at=self._now(),
            due=request.due,
            every_minutes=(
                round(request.every.total_seconds() / 60) if request.every is not None else None
            ),
            times=request.times,
            page_url=request.page_url[:4_096],
            files=[file.name for file in request.files],
            upload_host=request.upload_host,
            tab_id=tab_id,
        )
        # Known before the copying starts, so that a save meanwhile keeps the new folder.
        self._checks.append(check)
        try:
            await asyncio.to_thread(self._store.keep_files, check.check_id, request.files)
        except OSError as error:
            self._checks.remove(check)
            raise CheckLimitError("The files for this check could not be stored.") from error
        await self._save()
        return check

    async def cancel(self, check_id: str) -> None:
        """Remove a plan; a check that is already running is stopped like any other task."""
        if self._running is not None and self._running[0].check_id == check_id:
            self._running[1].stopped = True
        self._checks = [check for check in self._checks if check.check_id != check_id]
        await self._save()

    def payload(self) -> list[dict[str, object]]:
        """The plan as the panel shows it, soonest first."""
        now = self._now()
        running = self._running[0] if self._running is not None else None
        shown = {check.check_id: check for check in self._checks}
        if running is not None:
            shown[running.check_id] = running
        return [
            {
                "checkId": check.check_id,
                "label": check.label,
                "dueAt": check.due.astimezone(UTC).isoformat(),
                "number": max(1, check.started if check is running else check.started + 1),
                "total": check.times,
                "state": "running"
                if check is running
                else "waiting"
                if check.due <= now
                else "planned",
                **({"everyMinutes": check.every_minutes} if check.every_minutes else {}),
                **({"until": check.until} if check.until else {}),
            }
            for check in sorted(shown.values(), key=lambda check: check.due)
        ]

    async def _save(self) -> None:
        self._store.save(self._checks)
        running = [self._running[0]] if self._running is not None else []
        self._store.remove_other_files({check.check_id for check in [*self._checks, *running]})
        self._wake.set()
        await self._changed()

    async def _loop(self) -> None:
        while True:
            try:
                delay = await self._step()
            except Exception as error:
                # One faulty check must not end every later one.
                logger.exception("A planned check failed", extra={"error": type(error).__name__})
                delay = self._poll_seconds
            self._wake.clear()
            try:
                async with asyncio.timeout(delay):
                    await self._wake.wait()
            except TimeoutError:
                pass

    async def _step(self) -> float:
        """Start the most overdue check if possible and return the time until the next look."""
        now = self._now()
        upcoming = min(self._checks, key=lambda check: check.due, default=None)
        self._stay_awake(upcoming is not None and upcoming.due - now < _STAY_AWAKE)
        if upcoming is None:
            self._waiting = False
            return self._poll_seconds
        if upcoming.due > now:
            self._waiting = False
            return min(self._poll_seconds, (upcoming.due - now).total_seconds())
        if not self._ready():
            if not self._waiting:
                self._waiting = True
                await self._changed()
            return min(self._poll_seconds, _BUSY_POLL_SECONDS)
        self._waiting = False
        await self._carry_out(upcoming)
        return 0

    async def _carry_out(self, check: ScheduledCheck) -> None:
        planned = check.due
        check.started += 1
        occurrence = CheckRun(
            task=check.task,
            user_request=check.user_request,
            requested_at=check.requested_at,
            number=check.started,
            times=check.times,
            until=check.until,
            page_url=check.page_url,
            late=max(timedelta(), self._now() - planned),
            files=self._store.files_of(check),
            upload_host=check.upload_host,
        )
        if check.started >= check.times or check.every_minutes is None:
            self._checks.remove(check)
        else:
            # Missed occurrences are not made up for one after another.
            check.due = max(planned, self._now()) + timedelta(minutes=check.every_minutes)
        self._running = (check, occurrence)
        await self._save()
        finished = False
        try:
            finished = await self._run(check, occurrence)
        finally:
            self._running = None
            if occurrence.stopped:
                self._checks = [known for known in self._checks if known is not check]
            elif not finished and check not in self._checks and not check.retried:
                # Chrome closed during the last occurrence, so the user got no answer.
                check.retried = True
                check.started -= 1
                self._checks.append(check)
            await self._save()

    def _stay_awake(self, wanted: bool) -> None:
        if wanted and self._awake is None:
            self._awake = keep_awake()
            self._awake.__enter__()
        elif not wanted and self._awake is not None:
            awake, self._awake = self._awake, None
            awake.__exit__(None, None, None)
