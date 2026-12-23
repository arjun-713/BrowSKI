"""Long-task behaviour in real headless Chrome with an offline model."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_general_tasks import (
    Action,
    OfflineModel,
    _click,  # pyright: ignore[reportPrivateUsage]
    _config,  # pyright: ignore[reportPrivateUsage]
    _done,  # pyright: ignore[reportPrivateUsage]
)

from browser_agent.engines.contracts import EngineEvent, EngineResult, EngineStatus
from browser_agent.engines.fast_contract import FastDecision, FastRequest, Operation
from browser_agent.engines.general import run_general
from browser_agent.engines.lifecycle import ActionApproval

pytestmark = pytest.mark.skipif(
    os.environ.get("BROWSKI_ENGINE_E2E") != "1",
    reason="opt-in real Browser Use/headless Chrome with offline inference only",
)


def _open(url: str) -> Action:
    return {"navigate": {"url": url, "new_tab": False}}


def _schema(request: httpx.Request) -> dict[str, Any]:
    response_format = json.loads(request.content).get("response_format", {})
    return response_format.get("json_schema", {}).get("schema", {})


def _is_judge(request: httpx.Request) -> bool:
    return "verdict" in _schema(request).get("properties", {})


async def _run(
    transport: Any, goal: str = "Read the articles.", **options: Any
) -> tuple[EngineResult, list[EngineEvent]]:
    events: list[EngineEvent] = []

    async def sink(event: EngineEvent) -> None:
        events.append(event)

    call_options = {
        key: options.pop(key) for key in ("approve_action", "local_provider") if key in options
    }
    result = await run_general(
        goal,
        _config(**options),
        api_key="offline-only",
        model_transport=httpx.MockTransport(transport),
        event_sink=sink,
        **call_options,
    )
    return result, events


async def test_rejected_answer_gets_the_finding_and_a_corrected_round(article_site: str) -> None:
    model = OfflineModel(
        [
            _open(f"{article_site}/index.html"),
            _done("First answer"),
            _open(f"{article_site}/botany.html"),
            _done("Corrected answer"),
        ],
        verdict=False,
    )
    judged_tasks: list[str] = []
    bodies: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        text = request.content.decode()
        bodies.append(text)
        if _is_judge(request):
            judged_tasks.append(text)
            model.verdict = len(judged_tasks) == 2
        return model(request)

    result, events = await _run(transport, goal="Report the botany heading.", review_rounds=2)
    assert result.status is EngineStatus.COMPLETED, result.model_dump()
    assert result.answer == "Corrected answer" and result.steps == 4
    assert any("An independent check did not accept" in body for body in bodies)
    assert all("Report the botany heading." in task for task in judged_tasks)
    assert any(event.label == "Checking the answer again" for event in events)


async def test_an_answer_the_agent_stands_by_is_not_checked_a_third_time(
    article_site: str,
) -> None:
    model = OfflineModel(
        [_open(f"{article_site}/botany.html"), _done("Botany"), _done("Botany")], verdict=False
    )
    result, _ = await _run(model, review_rounds=2)
    assert result.status is EngineStatus.PARTIALLY_COMPLETED and not result.verified
    assert result.answer == "Botany" and model.judges == 2


async def test_judge_receives_values_traced_to_the_page_that_showed_them(
    article_site: str, tmp_path: Path
) -> None:
    (tmp_path / "price.html").write_text(
        "<h1>Lamp</h1><p>Total £1,234.56 today</p>"
        "<button aria-label='Final price pending'></button>"
    )
    model = OfflineModel(
        [_open(f"{article_site}/price.html"), _done("The lamp costs £1,234.56, not £987.65.")]
    )
    judge_input: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        if _is_judge(request):
            judge_input.append(json.loads(request.content)["messages"][-1]["content"][0]["text"])
        return model(request)

    result, _ = await _run(transport)
    assert result.verified
    assert f"seen on {article_site}/price.html" in judge_input[0]
    assert "987.65 [answer:" in judge_input[0] and "not found on any" in judge_input[0]
    # The agent sees names that are not in the visible text, so the judge must know them too.
    assert "Final price pending" in judge_input[0].split("as the agent saw it when it answered")[1]


async def test_temporary_outage_is_waited_out_and_the_task_completes(article_site: str) -> None:
    model = OfflineModel([_open(f"{article_site}/botany.html"), _done("Botany")])
    outage = {"left": 6}

    def transport(request: httpx.Request) -> httpx.Response:
        if model.position == 1 and outage["left"]:
            outage["left"] -= 1
            return httpx.Response(503, json={"error": {"message": "busy"}})
        return model(request)

    result, events = await _run(transport, outage_delays=(0.01, 0.01, 0.01))
    assert result.status is EngineStatus.COMPLETED, result.model_dump()
    assert result.provider_errors == 6 and result.recovery_count == 2
    assert any((event.label or "").startswith("OpenAI is unavailable") for event in events)


async def test_no_quota_stops_at_once_with_an_actionable_reason() -> None:
    def transport(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"code": "insufficient_quota", "message": "x"}})

    result, _ = await _run(transport, outage_delays=(30,))
    assert result.status is EngineStatus.FAILED and result.failure_phase == "provider"
    assert result.error is not None and "no remaining quota" in result.error


async def test_nearly_spent_call_budget_reports_what_was_found(article_site: str) -> None:
    pages = [_open(f"{article_site}/{name}.html") for name in ("index", "botany")] * 9
    model = OfflineModel([*pages, _done("Found Botany; the rest is missing.", success=False)])
    done_only: list[bool] = []

    def transport(request: httpx.Request) -> httpx.Response:
        if not _is_judge(request):
            schema = json.dumps(_schema(request))
            done_only.append('"navigate"' not in schema)
        return model(request)

    result, _ = await _run(transport, max_calls=20)
    assert result.status is EngineStatus.PARTIALLY_COMPLETED, result.model_dump()
    assert result.answer == "Found Botany; the rest is missing."
    assert done_only[-1] and not any(done_only[:-1])


async def test_repeated_failures_get_a_recovery_round(article_site: str) -> None:
    bad: Action = {"click": {"index": 99999}}
    model = OfflineModel([bad, bad, _open(f"{article_site}/botany.html"), _done("Botany")])
    result, events = await _run(model, max_failures=2)
    assert result.status is EngineStatus.COMPLETED, result.model_dump()
    assert any(event.label == "Trying a different approach" for event in events)


async def test_early_findings_survive_more_than_thirty_steps(article_site: str) -> None:
    names = ("index", "botany")
    pages = [_open(f"{article_site}/{names[n % 2]}.html") for n in range(40)]
    model = OfflineModel([*pages, _done("Finished")])
    bodies: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode())
        response = model(request)
        if len(bodies) == 1:
            payload = json.loads(response.content)
            message = payload["choices"][0]["message"]
            message["content"] = message["content"].replace("Fixture task.", "First price 41.77.")
            return httpx.Response(200, json=payload)
        return response

    result, _ = await _run(transport)
    assert result.status is EngineStatus.COMPLETED and result.steps == 41
    assert "First price 41.77." in bodies[-2], "the last decision still sees the first finding"


async def test_approval_wait_is_not_charged_and_unrelated_page_updates_keep_it_valid(
    article_site: str, tmp_path: Path
) -> None:
    (tmp_path / "order.html").write_text(
        "<h1>Checkout</h1><p id=clock></p><script>setInterval(() => "
        "document.getElementById('clock').textContent = performance.now(), 50)</script>"
        "<form action='botany.html'><p>Total £20</p><button>Place order</button></form>"
    )
    model = OfflineModel(
        [_open(f"{article_site}/order.html"), _click("Place order"), _done("Ordered")]
    )

    async def slow_yes(_: ActionApproval) -> bool:
        await asyncio.sleep(6)
        return True

    result, _ = await _run(model, goal="Order it.", approve_action=slow_yes, timeout_seconds=9)
    assert result.status is EngineStatus.COMPLETED, result.model_dump()
    assert result.evidence is not None and result.evidence.headings == ["Botany"]


class _FirstMatch:
    """Offline stand-in for Laya that picks the first candidate."""

    name = "laya"
    model = "offline"

    async def predict(self, request: FastRequest) -> FastDecision:
        return FastDecision(
            observation_id=request.observation.id,
            provider=self.name,
            model=self.model,
            operation=Operation.CLICK,
            candidate_id=request.observation.candidates[0].id,
            latency_ms=1,
        )

    async def aclose(self) -> None:
        pass


async def test_one_hosted_decision_follows_and_reads_several_pages(
    article_site: str, tmp_path: Path
) -> None:
    for number in (1, 2, 3):
        link = f'<a href="p{number + 1}.html">Next page</a>' if number < 3 else ""
        (tmp_path / f"p{number}.html").write_text(
            f"<h1>Page {number}</h1><p>Item cost ${number}1.50</p>{'<br>' * 200}{link}"
            '<a href="p1.html">Next series</a>'
        )
    follow: Action = {"visit_pages": {"stops": ["next", "Next page"], "read_pages": True}}
    model = OfflineModel(
        [_open(f"{article_site}/p1.html"), follow, _done("$11.50, $21.50 and $31.50")]
    )
    bodies: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode())
        return model(request)

    result, _ = await _run(transport, local_provider=_FirstMatch())
    assert result.status is EngineStatus.COMPLETED, result.model_dump()
    assert result.steps == 3 and result.action_count == 3 and result.local_decisions == 1
    assert all(f"Item cost ${n}1.50" in bodies[2] for n in (1, 2, 3))


async def test_whole_lists_are_opened_and_tabulated_without_a_local_model(
    article_site: str, tmp_path: Path
) -> None:
    for name, prices in {"fish": ["9.00", "4.50", "6.00"], "birds": ["3.25"]}.items():
        for number, price in enumerate(prices, start=1):
            more = number < len(prices)
            (tmp_path / f"{name}-{number}.html").write_text(
                f"<meta charset=utf-8><title>{name.title()} | Shop</title><h1>{name}</h1>"
                f"<p>{len(prices)} result{'s' if len(prices) > 1 else ''}</p>"
                f"<p>Item</p><p>£{price}</p><p>Page {number} of {len(prices)}</p>"
                + (f'<a href="{name}-{number + 1}.html">next</a>' if more else "")
            )
    visit: Action = {
        "visit_pages": {
            "stops": [f"{article_site}/fish-1.html", f"{article_site}/birds-1.html"],
            "all_pages": True,
            "read_pages": False,
        }
    }
    columns = [{"unit": "results", "pick": "first"}, {"unit": "£", "pick": "lowest"}]
    tabulate: Action = {"tabulate_pages": {"columns": columns, "page_contains": "-"}}
    model = OfflineModel([visit, tabulate, visit, _done("Fish £4.50, birds £3.25")])
    bodies: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode())
        return model(request)

    result, _ = await _run(transport)
    assert result.status is EngineStatus.COMPLETED, result.model_dump()
    table = bodies[2]
    assert "| Fish | 3 | 4.50 | 3 |" in table and "| Birds | 1 | 3.25 | 1 |" in table
    assert "results (first) = 4" in table
    assert "4 of these pages had already been opened" in bodies[3]


async def test_a_broken_local_model_is_tried_once_and_its_reason_is_reported(
    article_site: str, tmp_path: Path
) -> None:
    (tmp_path / "links.html").write_text(
        '<a href="botany.html">Plants one</a><a href="p2.html">Plants two</a>'
    )
    calls = 0

    class Broken(_FirstMatch):
        async def predict(self, request: FastRequest) -> FastDecision:
            nonlocal calls
            calls += 1
            raise RuntimeError("Laya inference process exited.")

    follow: Action = {"visit_pages": {"stops": ["plants"]}}
    model = OfflineModel(
        [_open(f"{article_site}/links.html"), follow, follow, _done("Nothing", success=False)]
    )
    result, events = await _run(model, local_provider=Broken())
    failed = [e for e in events if e.kind == "browser_failed" and e.operation == "visit_pages"]
    assert calls == 1 and result.local_decisions == 0
    assert len(failed) == 2 and all("plants" in str(event.error) for event in failed)


async def test_following_links_still_needs_approval_for_a_risky_target(
    article_site: str, tmp_path: Path
) -> None:
    (tmp_path / "shop.html").write_text(
        "<h1>Shop</h1><button onclick=\"location.href='botany.html'\">Place order</button>"
    )
    follow: Action = {"visit_pages": {"stops": ["Place order"]}}
    model = OfflineModel(
        [_open(f"{article_site}/shop.html"), follow, _done("Declined", success=False)]
    )
    asked: list[str] = []

    async def deny(request: ActionApproval) -> bool:
        asked.append(request.reason)
        return False

    result, _ = await _run(
        model, approve_action=deny, local_provider=_FirstMatch(), review_rounds=2
    )
    assert asked == ["Placing an order or payment"] and result.action_count == 1
    assert result.steps == 3, "a declined action does not start another round"
