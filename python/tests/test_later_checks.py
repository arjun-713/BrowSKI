"""Planned checks: times, storage, order and what happens when Chrome is away."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from browser_agent.engines.later_checks import (
    CheckLaterAction,
    CheckLimitError,
    CheckRequest,
    CheckRun,
    CheckTimeError,
    due_time,
)
from browser_agent.extension.check_schedule import MAX_CHECKS, CheckScheduler, ScheduledCheck
from browser_agent.extension.service import ExtensionBridgeService

_NOW = datetime(2026, 12, 23, 15, 30, tzinfo=UTC)


def _plan(**values: object) -> CheckLaterAction:
    return CheckLaterAction.model_validate({"title": "Timer", "task": "Check the timer", **values})


def test_due_times_from_minutes_and_clock_times() -> None:
    local = _NOW.astimezone()
    assert due_time(_plan(minutes_from_now=10), local) == local + timedelta(minutes=10)
    later = local + timedelta(minutes=95)
    if later.date() == local.date():
        assert due_time(_plan(at=f"{later:%H:%M}"), local) == later
    earlier = local - timedelta(minutes=5)
    if earlier.date() == local.date():
        assert due_time(_plan(at=f"{earlier:%H:%M}"), local) == earlier + timedelta(days=1)
    assert due_time(_plan(at="2026-12-25 09:00"), local).strftime("%d %H:%M") == "25 09:00"


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({}, "either minutes_from_now or at"),
        ({"minutes_from_now": 5, "at": "10:00"}, "either minutes_from_now or at"),
        ({"at": "tomorrow"}, "HH:MM"),
        ({"at": "2020-01-01 10:00"}, "in the past"),
        ({"at": "2028-01-01 10:00"}, "days ahead"),
        ({"minutes_from_now": 5, "times": 3}, "repeat_every_minutes"),
    ],
)
def test_impossible_times_are_explained(values: dict[str, object], message: str) -> None:
    with pytest.raises(CheckTimeError, match=message):
        due_time(_plan(**values), _NOW.astimezone())


@dataclass
class _Clock:
    now: datetime = _NOW

    def __call__(self) -> datetime:
        return self.now


@dataclass
class _Service:
    """Stands in for the extension service: ready or not, and what it carried out."""

    ready: bool = True
    runs: list[CheckRun] = field(default_factory=list[CheckRun])
    act: Callable[[CheckRun], Awaitable[bool]] | None = None

    async def run(self, check: ScheduledCheck, occurrence: CheckRun) -> bool:
        self.runs.append(occurrence)
        return True if self.act is None else await self.act(occurrence)

    async def changed(self) -> None:
        return None


def _scheduler(path: Path, service: _Service, clock: _Clock) -> CheckScheduler:
    return CheckScheduler(
        path,
        ready=lambda: service.ready,
        run=service.run,
        changed=service.changed,
        now=clock,
        poll_seconds=0.01,
    )


def _request(
    minutes: int, *, task: str = "Check", every: int | None = None, times: int = 1, until: str = ""
) -> CheckRequest:
    return CheckRequest(
        task=task,
        due=_NOW + timedelta(minutes=minutes),
        every=timedelta(minutes=every) if every else None,
        times=times,
        until=until,
        page_url="https://example.com/timer",
        target_id="T",
    )


async def _settle() -> None:
    await asyncio.sleep(0.06)


async def test_runs_once_when_due_and_only_when_the_browser_is_free(tmp_path: Path) -> None:
    clock, service = _Clock(), _Service(ready=False)
    path = tmp_path / "checks.json"
    scheduler = _scheduler(path, service, clock)
    scheduler.start()
    try:
        await scheduler.add(_request(10), user_request="In ten minutes …", tab_id=7)
        assert path.stat().st_mode & 0o077 == 0
        await _settle()
        assert scheduler.payload()[0]["state"] == "planned" and service.runs == []
        clock.now += timedelta(minutes=25)
        await _settle()
        assert scheduler.payload()[0]["state"] == "waiting" and service.runs == []
        service.ready = True
        await asyncio.sleep(0.1)
        assert [run.number for run in service.runs] == [1]
        assert service.runs[0].late == timedelta(minutes=15)
        assert scheduler.payload() == [] and not path.exists()
    finally:
        await scheduler.close()


async def test_plans_survive_a_restart_of_the_service(tmp_path: Path) -> None:
    clock, service = _Clock(), _Service()
    first = _scheduler(tmp_path / "checks.json", service, clock)
    first.start()
    await first.add(_request(10), user_request="Original words", tab_id=7)
    await first.close()
    clock.now += timedelta(minutes=11)
    second = _scheduler(tmp_path / "checks.json", service, clock)
    second.start()
    await _settle()
    await second.close()
    assert [run.user_request for run in service.runs] == ["Original words"]


async def test_a_check_keeps_its_files_until_it_is_over(tmp_path: Path) -> None:
    clock, service, seen = _Clock(), _Service(), list[bytes]()
    invoice = tmp_path / "task" / "invoice.pdf"
    invoice.parent.mkdir()
    invoice.write_bytes(b"%PDF-1.4 the invoice")

    async def read(occurrence: CheckRun) -> bool:
        assert occurrence.upload_host == "example.com"
        assert "already approved uploading" in occurrence.goal(_NOW)
        seen.extend(path.read_bytes() for path in occurrence.files)
        return True

    service.act = read
    kept = tmp_path / "checks-files"
    first = _scheduler(tmp_path / "checks.json", service, clock)
    first.start()
    request = replace(_request(10), files=(invoice,), upload_host="example.com")
    await first.add(request, user_request="Upload it later", tab_id=7)
    cancelled = await first.add(
        replace(_request(20, task="Other"), files=(invoice,)), user_request="", tab_id=7
    )
    assert len(list(kept.iterdir())) == 2
    assert all(path.stat().st_mode & 0o077 == 0 for path in kept.rglob("*"))
    await first.cancel(cancelled.check_id)
    assert len(list(kept.iterdir())) == 1
    await first.close()
    # The task that planned it is over, and the service was restarted.
    invoice.unlink()
    (kept / "left-behind").mkdir()
    clock.now += timedelta(minutes=11)
    second = _scheduler(tmp_path / "checks.json", service, clock)
    second.start()
    await _settle()
    await second.close()
    assert seen == [b"%PDF-1.4 the invoice"]
    assert list(kept.iterdir()) == [], "nothing stays after the check"


async def test_repeats_do_not_pile_up_and_end_early(tmp_path: Path) -> None:
    clock = _Clock()

    async def act(run: CheckRun) -> bool:
        run.stopped = run.number == 3
        return True

    service = _Service(act=act)
    scheduler = _scheduler(tmp_path / "checks.json", service, clock)
    scheduler.start()
    try:
        await scheduler.add(
            _request(5, every=5, times=10, until="ready"), user_request="", tab_id=None
        )
        # The computer was off for an hour: one late check, not twelve.
        clock.now += timedelta(minutes=65)
        await _settle()
        assert [run.number for run in service.runs] == [1]
        for _ in range(4):
            clock.now += timedelta(minutes=5)
            await _settle()
        assert [run.number for run in service.runs] == [1, 2, 3]
        assert scheduler.payload() == []
    finally:
        await scheduler.close()


async def test_an_unanswered_check_is_repeated_once(tmp_path: Path) -> None:
    clock = _Clock()

    async def chrome_closed(_run: CheckRun) -> bool:
        return False

    service = _Service(act=chrome_closed)
    scheduler = _scheduler(tmp_path / "checks.json", service, clock)
    scheduler.start()
    try:
        await scheduler.add(_request(1), user_request="", tab_id=None)
        clock.now += timedelta(minutes=2)
        await asyncio.sleep(0.15)
        assert [run.number for run in service.runs] == [1, 1]
        assert scheduler.payload() == []
    finally:
        await scheduler.close()


async def test_cancel_duplicates_and_limit(tmp_path: Path) -> None:
    clock, service = _Clock(), _Service()
    scheduler = _scheduler(tmp_path / "checks.json", service, clock)
    scheduler.start()
    try:
        first = await scheduler.add(_request(10), user_request="", tab_id=None)
        again = await scheduler.add(_request(11), user_request="", tab_id=None)
        assert again is first, "a repeated tool call plans nothing new"
        for number in range(MAX_CHECKS - 1):
            await scheduler.add(_request(20, task=f"Other {number}"), user_request="", tab_id=None)
        with pytest.raises(CheckLimitError):
            await scheduler.add(_request(30, task="Too many"), user_request="", tab_id=None)
        await scheduler.cancel(first.check_id)
        clock.now += timedelta(minutes=12)
        await _settle()
        assert service.runs == []
    finally:
        await scheduler.close()


def test_the_later_task_knows_the_wait_is_over() -> None:
    run = CheckRun(
        task="Read the auction timer and report the price",
        user_request="Check this after ten minutes and update me",
        requested_at=_NOW - timedelta(minutes=10),
        number=2,
        times=5,
        until="the auction has ended",
    )
    goal = run.goal(_NOW)
    assert "planned at 15:20 and is due now (15:30)" in goal
    assert "check 2 of 5" in goal and "stop_checks" in goal
    assert not run.last


def _service_with_check(tmp_path: Path, *, until: str, number: int) -> Any:
    service = cast(Any, ExtensionBridgeService(tmp_path / "bridge.sock"))
    plan = {"check_id": "c", "title": "Parcel", "task": "Look", "user_request": "", "times": 3}
    service._scheduled_check = ScheduledCheck.model_validate(
        {**plan, "requested_at": _NOW, "due": _NOW, "until": until}
    )
    service._check = CheckRun("Look", "", _NOW, number, 3, until)
    return service


def test_a_wait_is_quiet_until_there_is_news(tmp_path: Path) -> None:
    service = _service_with_check(tmp_path, until="it has arrived", number=1)

    def announced(outcome: str) -> bool:
        return service._check_extras(outcome)["check"]["announce"]

    assert not announced("verified_success"), "still waiting"
    # Signed out, for example: the user hears of it once, not every time.
    assert announced("partially_completed") and not announced("partially_completed")
    assert not announced("verified_success")
    service._check.stopped = True
    assert announced("partially_completed") is True
    assert not service._check.stopped, "an unconfirmed arrival does not end the checks"
    service._check.stopped = True
    assert announced("verified_success") and service._check.stopped

    assert _service_with_check(tmp_path, until="it has arrived", number=3)._check_extras(
        "verified_success"
    )["check"]["announce"], "the last check always reports"
    assert _service_with_check(tmp_path, until="", number=1)._check_extras("verified_success")[
        "check"
    ]["announce"], "a plain repeat reports every time"
