"""Working-time budgets, source tracing and outage classification without a browser."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from browser_agent.engines.evidence import EvidenceLog, answer_values
from browser_agent.engines.general_inference import InferenceMeter, classify_failure
from browser_agent.engines.local_path import (
    _named_match,  # pyright: ignore[reportPrivateUsage]
    _shortlist,  # pyright: ignore[reportPrivateUsage]
    _Target,  # pyright: ignore[reportPrivateUsage]
)
from browser_agent.engines.page_values import RankValuesAction, parse_number
from browser_agent.engines.task_clock import TaskClock


def test_clock_excludes_waiting_for_the_user() -> None:
    now = [0.0]
    clock = TaskClock(100, now=lambda: now[0])
    now[0] = 10
    with clock.waiting():
        now[0] = 1010
        assert clock.active_seconds == 10, "an open approval is not working time"
        with clock.waiting():
            now[0] = 1020
    now[0] = 1030
    assert clock.active_seconds == 20 and clock.remaining == 80


async def test_step_limit_pauses_while_waiting_and_still_ends_a_hung_step() -> None:
    clock = TaskClock(60)
    async with clock.step_limit(0.1):
        with clock.waiting():
            await asyncio.sleep(0.25)
    with pytest.raises(TimeoutError):
        async with clock.step_limit(0.1):
            with clock.waiting():
                await asyncio.sleep(0.15)
            await asyncio.sleep(5)


def test_evidence_traces_values_to_the_matching_page_and_flags_missing_ones() -> None:
    log = EvidenceLog()
    log.record_page("https://x.test/Bhutan", "Bhutan", "Population 777,486 Area 38,394 km2")
    log.record_page("https://x.test/Laos", "Laos", "Population 7,443,000 in 2,021 villages")
    log.record_page("https://x.test/list", "Countries", "Ranks 777,486 other text")
    log.record_action("Opened x.test", "https://x.test/Laos")
    report = log.report("| Bhutan | 777486 | 38,394 |\n| Laos | 9,999,999 | 12 |")
    assert "777486 [answer: | Bhutan" in report and "seen on https://x.test/Bhutan" in report
    assert "9999999 [answer: | Laos | 9999999 | 12 |] not found" in report
    assert "Opened x.test (https://x.test/Laos)" in report
    assert not any(value == "12" for value, _ in answer_values("12 items"))
    # A longer number that merely contains the value is not a sighting.
    log.record_page("https://x.test/id", "Order", "Reference 91234567")
    assert "123456 [answer: 123456] not found" in log.report("123456")


def test_code_ranks_every_value_across_pages_and_the_judge_sees_it() -> None:
    log = EvidenceLog()
    rows = [f"Book {n}\n£{20 + n}.50\nIn stock" for n in range(30)]
    log.record_page("https://x.test/fantasy/1", "", "\n".join(rows))
    log.record_page("https://x.test/fantasy/2", "", "Myriad\n£1,058.75\nPenny\n£ 3")
    log.record_page("https://x.test/crime/1", "", "Other\n£0.10")
    ranking = log.rank(RankValuesAction(unit="£", page_contains="fantasy", count=1))
    assert "32 values" in ranking and "on 2 pages" in ranking
    assert "Lowest:\n- 3 — " in ranking and "Penny | £ 3" in ranking
    assert "Highest:\n- 1058.75 — " in ranking and "Myriad | £1,058.75" in ranking
    assert "0.1" not in ranking and ranking[:300] in log.report("£1,058.75")
    log.record_page("https://x.test/news", "", "A story\n1,377 points by x\nB\n1 point by y")
    popular = log.rank(RankValuesAction(unit="point", at_least=300))
    assert "1 values in the requested range" in popular and "A story | 1,377 points" in popular
    assert "No number with the unit" in log.rank(RankValuesAction(unit="kg"))


@pytest.mark.parametrize(
    "text,number",
    [
        ("1,234.56", 1234.56),
        ("1.234,56", 1234.56),
        ("1,00,000", 100000),
        ("12,50", 12.5),
        ("1,234", 1234),
        ("58.75", 58.75),
        ("1.234.567", 1234567),
    ],
)
def test_numbers_are_read_by_their_separators(text: str, number: float) -> None:
    assert parse_number(text) == number


def test_evidence_stays_bounded() -> None:
    log = EvidenceLog()
    for number in range(400):
        log.record_page(f"https://x.test/{number}", "", f"page {number} " + "x" * 50_000)
        log.record_action(f"Opened {number}", None)
    report = log.report("\n".join(f"value {n}.5" for n in range(1000)))
    assert len(report) <= 40_000
    assert len(log._pages) < 200  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(
    "status,code,transient",
    [
        (401, None, False),
        (403, None, False),
        (404, "model_not_found", False),
        (400, None, False),
        (429, "insufficient_quota", False),
        (429, "rate_limit_exceeded", True),
        (500, None, True),
        (503, None, True),
    ],
)
def test_only_temporary_provider_failures_are_waited_out(
    status: int, code: str | None, transient: bool
) -> None:
    body = json.dumps({"error": {"message": "private provider text", "code": code}}).encode()
    failure = classify_failure(status, body)
    assert failure.transient is transient
    assert "private provider text" not in failure.summary
    assert classify_failure(status, b"<html>").transient is (status in {429, 500, 503})


async def test_meter_counts_tokens_and_clears_failure_after_recovery() -> None:
    async def emit(kind: str, **_: object) -> None:
        pass

    meter = InferenceMeter(5, emit)
    await meter.finished(1, httpx.ConnectError("offline"))
    assert meter.failure is not None and meter.failure.transient and meter.errors == 1
    usage = {"usage": {"prompt_tokens": 30, "completion_tokens": 4}}
    await meter.finished(1, httpx.Response(200, json=usage))
    assert meter.failure is None
    assert (meter.input_tokens, meter.output_tokens) == (30, 4)


def test_local_link_choice_is_deterministic_when_one_name_matches() -> None:
    targets = [
        _Target(0, "Next", "link", "https://x.test/2"),
        _Target(1, "Mystery", "link", "https://x.test/mystery"),
        _Target(2, "Mystery", "link", "https://x.test/other"),
        _Target(3, "Save", "button", ""),
        _Target(4, "Save", "button", ""),
    ]
    assert _named_match(" next ", targets) == targets[0]
    assert _named_match("mystery", targets) is None, "two destinations need a decision"
    assert _named_match("save", targets) is None, "two buttons need a decision"
    arrows = [
        _Target(0, "Next →", "link", "https://x.test/2"),
        _Target(1, "Next of kin", "link", "https://x.test/kin"),
        _Target(2, "»", "link", "https://x.test/9"),
        _Target(3, "Albert Einstein (about)", "link", "https://x.test/einstein"),
    ]
    assert _named_match("next", arrows) == arrows[0], "the same name beats a longer one"
    assert _named_match("»", arrows) == arrows[2]
    assert _named_match("Einstein about", arrows) == arrows[3]
    assert _named_match("previous", arrows) is None
    many = [_Target(n, f"Item {n}", "link", "") for n in range(300)]
    many.append(_Target(300, "Next page", "link", ""))
    chosen = _shortlist("next page", many)
    assert len(chosen) == 120 and chosen[-1].label == "Next page"
