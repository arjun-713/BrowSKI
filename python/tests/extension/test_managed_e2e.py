"""Packaged BROWSKI 2.0 engine acceptance and frozen local navigation cases."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import expect

from .panel_controls import (
    close_settings,
    expect_outcome,
    open_settings,
    save_settings,
    send_task,
    stamp,
)
from .test_browser_e2e import (
    ProductHarness,
)
from .test_browser_e2e import (
    attached_harness as attached_harness,
)
from .test_browser_e2e import (
    pytestmark as pytestmark,
)


@pytest.mark.skipif(os.environ.get("BROWSKI_LAYA_E2E") != "1", reason="prepared CPU Laya required")
async def test_managed_laya_multistep_task_from_panel_uses_no_hosted_inference(
    attached_harness: ProductHarness,
    article_site: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from browser_agent.engines import product

    def deny_hosted_credentials() -> None:
        raise AssertionError("Local task must not access OpenAI credentials")

    monkeypatch.setattr(product, "configured_openai_api_key", deny_hosted_credentials)
    panel = attached_harness.panel
    await open_settings(panel, advanced=True)
    await panel.get_by_label("Engine", exact=True).select_option("fast")
    checkpoint = Path(__file__).parents[3] / ".browser-data/laya-browser-v19s"
    await panel.get_by_label("Local Laya checkpoint").fill(str(checkpoint))
    await panel.get_by_label("Allow paid API usage").uncheck()
    await save_settings(panel)
    await close_settings(panel)
    await panel.locator(".task-outcome-fields > summary").click()
    await panel.get_by_label("Starting page", exact=True).fill(f"{article_site}/index.html")
    await panel.get_by_label("Expected final page URL").fill(f"{article_site}/leaf.html")
    await panel.get_by_label("Expected page heading").fill("Leaf structure")
    await send_task(panel, "Open Botany, then open its Leaf structure article.")
    await expect(stamp(panel, "Verified")).to_be_visible(timeout=120_000)
    assert attached_harness.service.runtime_session is not None
    assert attached_harness.service.runtime_session["provider"] == "laya"
    await expect(panel.get_by_label("Run statistics")).to_contain_text("0 model calls")


def _first_look_cases() -> list[dict[str, Any]]:
    root = Path(__file__).parents[3]
    data = json.loads((root / "benchmarks/synthetic/v2-navigation-first-look.json").read_text())
    return cast(list[dict[str, Any]], data["cases"])


@pytest.mark.skipif(
    os.environ.get("BROWSKI_V2_HOLDOUT_E2E") != "1",
    reason="explicit first-look CPU Laya evaluation; no paid inference",
)
@pytest.mark.parametrize("case", _first_look_cases(), ids=lambda case: case["id"])
async def test_frozen_navigation_first_look_from_packaged_panel(
    attached_harness: ProductHarness,
    article_site: str,
    tmp_path: Path,
    case: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import html

    from browser_agent.engines import product
    from browser_agent.engines.contracts import EngineResult

    for relative, page in case["pages"].items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        links = " ".join(
            f'<a href="{html.escape(link["href"], quote=True)}">{html.escape(link["label"])}</a>'
            for link in page["links"]
        )
        path.write_text(
            f"<title>{html.escape(page['heading'])}</title><h1>{html.escape(page['heading'])}</h1>{links}"
        )
    done = asyncio.Event()
    results: list[EngineResult] = []
    original = product.execute_managed_task

    async def measured(*args: Any, **kwargs: Any) -> EngineResult:
        result = await original(*args, **kwargs)
        results.append(result)
        done.set()
        return result

    monkeypatch.setattr(product, "execute_managed_task", measured)
    panel = attached_harness.panel
    await open_settings(panel, advanced=True)
    await panel.get_by_label("Engine", exact=True).select_option("fast")
    await panel.get_by_label("Local Laya checkpoint").fill(
        str(Path(__file__).parents[3] / ".browser-data/laya-browser-v19s")
    )
    await panel.get_by_label("Allow paid API usage").uncheck()
    await save_settings(panel)
    await close_settings(panel)
    await panel.locator(".task-outcome-fields > summary").click()
    await panel.get_by_label("Starting page", exact=True).fill(f"{article_site}/{case['start']}")
    await panel.get_by_label("Expected final page URL").fill(f"{article_site}/{case['final']}")
    await panel.get_by_label("Expected page heading").fill(case["heading"])
    await send_task(panel, case["goal"])
    await asyncio.wait_for(done.wait(), 150)
    result = results[0]
    record = {
        "suite": "v2-navigation-first-look-2026-10-18",
        "case": case["id"],
        **result.model_dump(mode="json"),
    }
    print("BROWSKI_METRIC " + json.dumps(record))
    assert result.generative_calls == 0
    assert result.verified, record
    assert result.action_count >= case["min_actions"]
    await expect(stamp(panel, "Verified")).to_be_visible()


@pytest.mark.skipif(os.environ.get("BROWSKI_LAYA_E2E") != "1", reason="prepared CPU Laya required")
@pytest.mark.parametrize("attached_harness", ["fast"], indirect=True)
@pytest.mark.parametrize("task_kind", ["navigation", "fields", "native", "submit", "tabs"])
async def test_fresh_default_runs_local_task_without_legacy_attachment(
    attached_harness: ProductHarness,
    article_site: str,
    monkeypatch: pytest.MonkeyPatch,
    task_kind: str,
    tmp_path: Path,
) -> None:
    from browser_agent.engines import product

    def no_hosted_credentials() -> None:
        raise AssertionError("Local default must not access hosted credentials")

    monkeypatch.setattr(product, "configured_openai_api_key", no_hosted_credentials)
    panel = attached_harness.panel
    await open_settings(panel, advanced=True)
    await expect(panel.get_by_label("Engine", exact=True)).to_have_value("fast")
    assert await panel.get_by_role("button", name="Capture active tab").count() == 0
    await close_settings(panel)
    await panel.locator(".task-outcome-fields > summary").click()
    if task_kind == "fields":
        (tmp_path / "fields.html").write_text(
            '<h1>Draft form</h1><label>Name<input name="name"></label>'
            '<label>City<input name="city"></label>'
        )
    elif task_kind == "native":
        (tmp_path / "native.html").write_text("""
            <h1>Native controls</h1>
            <label>Departure<input type="date" name="departure"
              min="2026-10-01" max="2026-12-31" required></label>
            <label>Color<select name="color" required><option value="">Choose</option>
            <option value="r">Red</option><option value="b">Blue</option></select></label>
        """)
    elif task_kind == "submit":
        (tmp_path / "submit.html").write_text("""
            <h1>Draft form</h1><form action="/receipt.html" method="get">
            <label>Name<input name="name" required></label>
            <label>City<input name="city" required></label>
            <button type="submit">Save demo record</button></form>
        """)
        (tmp_path / "receipt.html").write_text("<h1>Saved local draft</h1>")
    elif task_kind == "tabs":
        (tmp_path / "panel-tabs.html").write_text(
            "<title>Task start</title><h1>Task start</h1>"
            '<a href="/panel-reference.html" target="_blank">Reference</a>'
        )
        (tmp_path / "panel-reference.html").write_text(
            "<title>Reference</title><h1>Reference</h1>"
            '<a href="/panel-tab-receipt.html">Receipt</a>'
        )
        (tmp_path / "panel-tab-receipt.html").write_text("<h1>Reference receipt</h1>")
    scenarios = {
        "navigation": (
            "botany.html",
            "Botany",
            f"Open the Botany article from {article_site}/index.html",
        ),
        "fields": (
            "fields.html",
            "Draft form",
            f'Open {article_site}/fields.html; set "Name" to "Ada"; fill "City" with "Pune".',
        ),
        "native": (
            "native.html",
            "Native controls",
            f"Open {article_site}/native.html; "
            'set "Departure" to "2026-11-03"; set "Color" to "Blue".',
        ),
        "submit": (
            "receipt.html?name=Ada&city=Pune",
            "Saved local draft",
            f'Open {article_site}/submit.html; set "Name" to "Ada"; '
            'fill "City" with "Pune"; click "Save demo record".',
        ),
        "tabs": (
            "panel-tab-receipt.html",
            "Reference receipt",
            f"Open {article_site}/panel-tabs.html; open Reference in its supporting tab, "
            "then open that page's Receipt link.",
        ),
    }
    path, heading, goal = scenarios[task_kind]
    await panel.get_by_label("Expected final page URL").fill(f"{article_site}/{path}")
    await panel.get_by_label("Expected page heading").fill(heading)
    # Exercise the normal task-link start path instead of the debug starting-page field.
    await send_task(panel, goal)
    if task_kind in {"fields", "native", "submit"}:
        seen: set[str] = set()
        expected_approvals = 3 if task_kind == "submit" else 2
        for _ in range(expected_approvals):

            async def next_approval() -> dict[str, object]:
                while True:
                    pending = attached_harness.service._pending_approval  # pyright: ignore[reportPrivateUsage]
                    if pending is not None and pending["approvalId"] not in seen:
                        return pending
                    await asyncio.sleep(0.05)

            pending = await asyncio.wait_for(next_approval(), 60)
            seen.add(str(pending["approvalId"]))
            details = cast(dict[str, str], pending["details"])
            await expect(panel.get_by_role("heading", name=f"{details['action']}?")).to_be_visible()
            await panel.get_by_role("button", name="Approve action", exact=True).click()
        assert len(seen) == expected_approvals
    await expect(stamp(panel, "Verified")).to_be_visible(timeout=120_000)
    assert attached_harness.service.runtime_session is not None
    assert attached_harness.service.runtime_session["browserMode"] == "managed"
    assert attached_harness.service._browser_session is None  # pyright: ignore[reportPrivateUsage]


def _offline_reply(action: dict[str, Any]) -> httpx.Response:
    message = {"role": "assistant", "content": json.dumps({"action": [action]})}
    return httpx.Response(
        200,
        json={
            "id": "offline-panel-task",
            "object": "chat.completion",
            "created": 1,
            "model": "offline-fixture",
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    )


def _offered_index(request: httpx.Request, element_id: str) -> int:
    """The index that the observed page text gives an element, as a model would read it."""
    matches = re.findall(
        rf"\[(\d+)\]<[^>]*?\bid={element_id}\b", json.dumps(request.read().decode())
    )
    assert matches, f"#{element_id} was not offered to the model"
    return int(matches[-1])


@pytest.mark.parametrize("attached_harness", ["general"], indirect=True)
@pytest.mark.parametrize("response", ["approve", "decline", "stop", "changed"])
async def test_general_works_in_the_users_tab_and_asks_before_a_risky_click(
    attached_harness: ProductHarness,
    article_site: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    response: str,
) -> None:
    """Real agent, relay and panel; scripted inference proves plumbing, not accuracy."""
    from browser_agent.engines import general, product
    from browser_agent.engines.contracts import EngineResult
    from browser_agent.engines.general import GeneralConfig

    (tmp_path / "shop.html").write_text("""
        <h1>Checkout</h1><label>Name<input id="name"></label>
        <button id="order" onclick="history.replaceState({}, '', '/receipt.html');
          document.body.innerHTML = '<h1>Order placed</h1>'">Place order</button>
    """)
    results: list[EngineResult] = []
    calls = 0
    original_run = general.run_general

    def offline_model(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _offline_reply(
                {"navigate": {"url": f"{article_site}/shop.html", "new_tab": False}}
            )
        if calls == 2:
            index = _offered_index(request, "name")
            return _offline_reply({"input": {"index": index, "text": "Ada", "clear": True}})
        if calls == 3:
            return _offline_reply({"click": {"index": _offered_index(request, "order")}})
        return _offline_reply({"done": {"text": "The order was placed.", "success": True}})

    async def offline_run(goal: str, config: GeneralConfig, **kwargs: Any) -> EngineResult:
        bounded = config.model_copy(update={"max_calls": 5, "max_steps": 6, "review_rounds": 0})
        transport = httpx.MockTransport(offline_model)
        results.append(await original_run(goal, bounded, model_transport=transport, **kwargs))
        return results[-1]

    monkeypatch.setattr(general, "run_general", offline_run)
    monkeypatch.setattr(product, "configured_openai_api_key", lambda: "offline-fixture-only")
    panel, tab = attached_harness.panel, attached_harness.demo
    await expect_outcome(panel, f"{article_site}/receipt.html", "Order placed")
    await send_task(panel, f"Open {article_site}/shop.html and order for Ada.")

    question = panel.get_by_role("heading", name="Click “Place order”?")
    await expect(question).to_be_visible(timeout=50_000)
    await expect(tab.get_by_label("Name")).to_have_value("Ada")
    assert tab.url.endswith("/shop.html"), "the order waits for the user"
    # The card stays usable for as long as the engine waits, not for one minute.
    await expect(panel.get_by_role("timer")).to_have_text(re.compile(r"^(30:00|29:\d\d)$"))
    if response == "changed":
        await tab.get_by_label("Name").fill("Changed after review")
    button = {"decline": "Decline", "stop": "Stop task"}.get(response, "Approve action")
    await panel.get_by_role("button", name=button, exact=True).click()
    await expect(question).not_to_be_visible(timeout=30_000)
    await expect(
        stamp(panel, "Verified" if response == "approve" else "Not verified")
    ).to_be_visible(timeout=30_000)

    result = results[0]
    assert result.verified is (response == "approve"), result.model_dump()
    assert (result.status.value == "cancelled") is (response == "stop")
    assert tab.url.endswith("/receipt.html") is (response == "approve")
    assert not tab.is_closed(), "the user's tab stays open"


@pytest.mark.parametrize("attached_harness", ["general"], indirect=True)
async def test_general_reads_and_uploads_a_file_attached_in_the_panel(
    attached_harness: ProductHarness,
    article_site: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The file travels panel, service, relay and page; scripted inference proves plumbing."""
    from browser_agent.engines import general, product
    from browser_agent.engines.contracts import EngineResult
    from browser_agent.engines.general import GeneralConfig

    (tmp_path / "apply.html").write_text("""
        <h1>Apply</h1><label>Resume<input type="file" id="cv"></label><p id="hash"></p>
        <script>document.querySelector('#cv').onchange = async event => {
          const bytes = await event.target.files[0].arrayBuffer();
          const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
          document.querySelector('#hash').textContent =
            [...digest].map(b => b.toString(16).padStart(2, '0')).join('');
          document.querySelector('h1').textContent = 'Resume received';
        }</script>
    """)
    # Longer than one transfer piece in the panel.
    resume = tmp_path / "resume.txt"
    resume.write_text("Reference code BRW-2044\n" + "experience line\n" * 60_000)
    requests: list[str] = []
    original_run = general.run_general

    def offline_model(request: httpx.Request) -> httpx.Response:
        requests.append(request.read().decode())
        match len(requests):
            case 1:
                url = f"{article_site}/apply.html"
                return _offline_reply({"navigate": {"url": url, "new_tab": False}})
            case 2:
                return _offline_reply({"read_attachment": {"file": "resume.txt"}})
            case 3:
                return _offline_reply({"upload_attachment": {"file": "resume.txt"}})
            case _:
                return _offline_reply({"done": {"text": "Uploaded resume.txt.", "success": True}})

    async def offline_run(goal: str, config: GeneralConfig, **kwargs: Any) -> EngineResult:
        bounded = config.model_copy(update={"max_calls": 5, "max_steps": 6, "review_rounds": 0})
        transport = httpx.MockTransport(offline_model)
        return await original_run(goal, bounded, model_transport=transport, **kwargs)

    monkeypatch.setattr(general, "run_general", offline_run)
    monkeypatch.setattr(product, "configured_openai_api_key", lambda: "offline-fixture-only")
    panel, tab = attached_harness.panel, attached_harness.demo
    await expect_outcome(panel, f"{article_site}/apply.html", "Resume received")
    await panel.get_by_label("Attach reference files").set_input_files(resume)
    await expect(panel.get_by_role("button", name="Remove resume.txt")).to_be_visible()
    await send_task(panel, f"Upload my resume at {article_site}/apply.html")

    question = panel.get_by_role("heading", name="Upload “resume.txt” to 127.0.0.1?")
    await expect(question).to_be_visible(timeout=50_000)
    assert await tab.locator("#hash").inner_text() == "", "nothing is sent before approval"
    await panel.get_by_role("button", name="Approve action", exact=True).click()
    await expect(stamp(panel, "Verified")).to_be_visible(timeout=30_000)
    digest = hashlib.sha256(resume.read_bytes()).hexdigest()
    assert await tab.locator("#hash").inner_text() == digest
    assert "resume.txt" in requests[0], "the model is told which files exist"
    assert "Reference code BRW-2044" in requests[2]
    store = attached_harness.service.socket_path.with_suffix(".attachments")
    assert not store.exists() or not any(store.iterdir()), "the copy is deleted with the task"


@pytest.mark.parametrize("attached_harness", ["general"], indirect=True)
async def test_a_planned_check_runs_in_the_background_and_updates_the_current_page(
    attached_harness: ProductHarness,
    article_site: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plan on one page, move on to another, and get the answer there."""
    from datetime import UTC, datetime

    from browser_agent.engines import general, product
    from browser_agent.engines.contracts import EngineResult
    from browser_agent.engines.general import GeneralConfig

    (tmp_path / "timer.html").write_text("""
        <title>Queue</title><h1>Queue</h1><p id="left">9 people ahead</p>
        <script>window.loaded = 'first load'</script>
    """)
    (tmp_path / "reading.html").write_text("<title>Reading</title><h1>Something else</h1>")
    requests: list[str] = []
    original_run = general.run_general

    def offline_model(request: httpx.Request) -> httpx.Response:
        requests.append(request.read().decode())
        match len(requests):
            case 1:
                plan = {
                    "title": "People ahead in the queue",
                    "task": "Read how many people are ahead",
                    "minutes_from_now": 10,
                    "repeat_every_minutes": 10,
                    "times": 2,
                }
                return _offline_reply({"check_later": plan})
            case 2:
                return _offline_reply({"done": {"text": "I will check at …", "success": True}})
            case _:
                text = "2 people are ahead of you." if "2 people ahead" in requests[-1] else "?"
                return _offline_reply({"done": {"text": text, "success": True}})

    async def offline_run(goal: str, config: GeneralConfig, **kwargs: Any) -> EngineResult:
        bounded = config.model_copy(update={"max_calls": 4, "max_steps": 4, "review_rounds": 0})
        transport = httpx.MockTransport(offline_model)
        return await original_run(goal, bounded, model_transport=transport, **kwargs)

    monkeypatch.setattr(general, "run_general", offline_run)
    monkeypatch.setattr(product, "configured_openai_api_key", lambda: "offline-fixture-only")
    panel, tab = attached_harness.panel, attached_harness.demo
    await tab.goto(f"{article_site}/timer.html")
    await tab.bring_to_front()
    await send_task(panel, "Check this after ten minutes and update me")
    planned = panel.get_by_role("region", name="Later")
    await expect(planned).to_contain_text("People ahead in the queue", timeout=50_000)
    await expect(planned).to_contain_text(re.compile(r"in (9|10) min"))
    await expect(panel.get_by_label("Task result")).to_be_visible(timeout=30_000)
    tabs_before = len(tab.context.pages)

    # Ten minutes later: the page moved on by itself, and the user reads something else.
    await tab.evaluate("document.querySelector('#left').textContent = '2 people ahead'")
    reading = await tab.context.new_page()
    await reading.goto(f"{article_site}/reading.html")
    await reading.bring_to_front()
    scheduler = attached_harness.service._checks  # pyright: ignore[reportPrivateUsage]
    scheduler._checks[0].due = datetime.now(UTC)  # pyright: ignore[reportPrivateUsage]

    slip = reading.locator("#browski-check-slip")
    await expect(slip).to_be_attached(timeout=50_000)
    assert await reading.evaluate("document.visibilityState") == "visible", "no focus stolen"
    assert await tab.evaluate("window.loaded") == "first load", "the page was not reloaded"
    assert len(tab.context.pages) == tabs_before + 1, "the planned tab was used again"
    await expect(planned).to_contain_text("2 of 2")
    await expect(panel.get_by_label("Task result")).to_contain_text("2 people are ahead of you.")
    assert "minutes_from_now" in requests[0]
    later = [request for request in requests if "The waiting time is over" in request]
    assert later and all("minutes_from_now" not in request for request in later), (
        "a check cannot plan further checks"
    )

    # The slip is out of the page's reach, so its buttons are used like a keyboard user would.
    worker = tab.context.service_workers[0]
    side_panels = """async (attempts) => {
        const open = () => chrome.runtime.getContexts({contextTypes: ['SIDE_PANEL']});
        while (!(await open()).length && attempts-- > 0)
            await new Promise((resolve) => setTimeout(resolve, 100));
        return (await open()).length;
    }"""
    assert await worker.evaluate(side_panels, 0) == 0
    for key in ("Tab", "Tab", "Enter"):
        await reading.keyboard.press(key)
    await expect(slip).to_have_count(0)
    assert await worker.evaluate(side_panels, 100) == 1, "See details opens the panel"

    scheduler._checks[0].due = datetime.now(UTC)  # pyright: ignore[reportPrivateUsage]
    await expect(slip).to_be_attached(timeout=50_000)
    await expect(planned).to_have_count(0)
    await reading.bring_to_front()
    for key in ("Tab", "Tab", "Tab", "Enter"):
        await reading.keyboard.press(key)
    await tab.wait_for_function("document.visibilityState === 'visible'", polling=100)


@pytest.mark.parametrize("attached_harness", ["general"], indirect=True)
async def test_a_downloaded_file_is_uploaded_later_as_approved_when_planned(
    attached_harness: ProductHarness,
    article_site: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Collect an invoice, plan its upload, approve once, and find the same bytes uploaded."""
    from datetime import UTC, datetime

    from browser_agent.engines import general, product
    from browser_agent.engines.contracts import EngineResult
    from browser_agent.engines.general import GeneralConfig

    invoice = b"%PDF-1.4\n" + bytes(range(256)) * 5_000
    (tmp_path / "invoice-17.pdf").write_bytes(invoice)
    (tmp_path / "order.html").write_text("""
        <h1>Order 17</h1><a id="get" href="invoice-17.pdf" download>Download invoice</a>
        <label>Signed invoice<input type="file" id="back"></label><p id="hash"></p>
        <script>document.querySelector('#back').onchange = async event => {
          const [file] = event.target.files;
          const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
          document.querySelector('#hash').textContent = file.name + ' ' +
            [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
        }</script>
    """)
    requests: list[str] = []
    original_run = general.run_general
    plan = {
        "title": "Upload the invoice",
        "task": "Upload invoice-17.pdf on this page",
        "minutes_from_now": 10,
        "files": ["invoice-17.pdf"],
        "upload_files": True,
    }

    def offline_model(request: httpx.Request) -> httpx.Response:
        requests.append(request.read().decode())
        due = [text for text in requests if "The waiting time is over" in text]
        if len(due) == 1:
            return _offline_reply({"upload_attachment": {"file": "invoice-17.pdf"}})
        if len(requests) == 1:
            return _offline_reply({"download_file": {"index": _offered_index(request, "get")}})
        if len(requests) == 2:
            return _offline_reply({"check_later": plan})
        return _offline_reply({"done": {"text": "That part is finished.", "success": True}})

    async def offline_run(goal: str, config: GeneralConfig, **kwargs: Any) -> EngineResult:
        bounded = config.model_copy(update={"max_calls": 5, "max_steps": 5, "review_rounds": 0})
        transport = httpx.MockTransport(offline_model)
        return await original_run(goal, bounded, model_transport=transport, **kwargs)

    monkeypatch.setattr(general, "run_general", offline_run)
    monkeypatch.setattr(product, "configured_openai_api_key", lambda: "offline-fixture-only")
    panel, tab = attached_harness.panel, attached_harness.demo
    downloads: list[str] = []
    tab.on("download", lambda download: downloads.append(download.suggested_filename))
    await tab.goto(f"{article_site}/order.html")
    await tab.bring_to_front()
    await send_task(panel, "Collect the invoice and upload it here in ten minutes")
    question = panel.get_by_role("heading", name="Upload “invoice-17.pdf” to 127.0.0.1?")
    await expect(question).to_be_visible(timeout=50_000)
    await expect(panel.get_by_text("Sending your file to this website at")).to_be_visible()
    await panel.get_by_role("button", name="Approve action", exact=True).click()
    planned = panel.get_by_role("region", name="Later")
    await expect(planned).to_contain_text("Upload the invoice", timeout=30_000)
    await expect(panel.get_by_label("Task result")).to_be_visible(timeout=30_000)
    assert downloads == ["invoice-17.pdf"], "the user has a normal download too"
    assert await tab.locator("#hash").inner_text() == ""

    scheduler = attached_harness.service._checks  # pyright: ignore[reportPrivateUsage]
    kept = scheduler._store._files  # pyright: ignore[reportPrivateUsage]
    assert [path.read_bytes() for path in kept.rglob("*.pdf")] == [invoice]
    scheduler._checks[0].due = datetime.now(UTC)  # pyright: ignore[reportPrivateUsage]
    digest = hashlib.sha256(invoice).hexdigest()
    await expect(tab.locator("#hash")).to_have_text(f"invoice-17.pdf {digest}", timeout=50_000)
    await expect(planned).to_have_count(0, timeout=30_000)
    due = next(text for text in requests if "The waiting time is over" in text)
    assert "already approved uploading" in due
    for _ in range(300):  # The copy goes when the check is completely over.
        if not list(kept.rglob("*.pdf")):
            break
        await asyncio.sleep(0.1)
    assert not list(kept.rglob("*.pdf"))


@pytest.mark.parametrize("attached_harness", ["general"], indirect=True)
async def test_the_agents_mouse_and_keyboard_are_visible_and_change_nothing(
    attached_harness: ProductHarness,
    article_site: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cursor follows real input, hides secrets and stays out of what the agent reads."""
    from browser_agent.engines import general, product
    from browser_agent.engines.contracts import EngineResult
    from browser_agent.engines.general import GeneralConfig

    (tmp_path / "join.html").write_text("""
        <h1>Join</h1><label>Name<input id="name"></label>
        <label>Passphrase<input id="phrase" type="password"></label>
        <label>Plan<select id="plan"><option>Free<option>Team</select></label>
        <button id="next" onclick="document.querySelector('dialog').showModal()">Continue</button>
        <dialog><p>Ready?</p><button id="finish" onclick="document.querySelector('dialog').close();
          document.querySelector('h1').textContent = 'Welcome'">Yes, continue</button></dialog>
    """)
    secret = "tulip-9041-harbour"
    observed: list[str] = []
    original_run = general.run_general
    steps: list[tuple[str, str, dict[str, Any]]] = [
        ("input", "name", {"text": "Ada Lovelace", "clear": True}),
        ("input", "phrase", {"text": secret, "clear": True}),
        ("select_dropdown", "plan", {"text": "Team"}),
        ("click", "next", {}),
        ("click", "finish", {}),
    ]

    def offline_model(request: httpx.Request) -> httpx.Response:
        observed.append(request.read().decode())
        turn = len(observed) - 2
        if turn < 0:
            url = f"{article_site}/join.html"
            return _offline_reply({"navigate": {"url": url, "new_tab": False}})
        if turn >= len(steps):
            return _offline_reply({"done": {"text": "Joined as Ada.", "success": True}})
        name, element, extra = steps[turn]
        return _offline_reply({name: {"index": _offered_index(request, element), **extra}})

    async def offline_run(goal: str, config: GeneralConfig, **kwargs: Any) -> EngineResult:
        bounded = config.model_copy(update={"max_calls": 9, "max_steps": 9, "review_rounds": 0})
        transport = httpx.MockTransport(offline_model)
        return await original_run(goal, bounded, model_transport=transport, **kwargs)

    monkeypatch.setattr(general, "run_general", offline_run)
    monkeypatch.setattr(product, "configured_openai_api_key", lambda: "offline-fixture-only")
    panel, tab = attached_harness.panel, attached_harness.demo
    cdp = cast(Any, await tab.context.new_cdp_session(tab))
    await cdp.send("DOM.enable")

    async def cursor() -> dict[str, dict[str, str]]:
        """Attributes of the cursor's parts, read through the closed shadow root."""
        nodes = (await cdp.send("DOM.getFlattenedDocument", {"depth": -1, "pierce": True}))["nodes"]
        parts: dict[str, dict[str, str]] = {}
        for node in nodes:
            flat = node.get("attributes", [])
            found: dict[str, str] = dict(zip(flat[::2], flat[1::2], strict=True))
            if found.get("class") in {"agent", "cursor-x", "target", "word"}:
                parts[found["class"]] = {**found, "id": str(node["nodeId"])}
        return parts

    words: set[str] = set()
    outlines: set[str] = set()
    asked = panel.get_by_role("button", name="Approve action", exact=True)
    await expect_outcome(panel, f"{article_site}/join.html", "Welcome")
    await send_task(panel, f"Join at {article_site}/join.html")
    resting: dict[str, dict[str, str]] = {}
    above_dialog = False
    async with asyncio.timeout(90):
        while not await stamp(panel, "Verified").count():
            if await asked.count():
                await asked.click()
            with contextlib.suppress(PlaywrightError):  # The page is just changing.
                shown = await cursor()
                if "agent" not in shown:
                    continue
                resting = shown
                words.add(shown.get("word", {}).get("data-word", ""))
                if "data-shown" in shown["target"]:
                    outlines.add(shown["target"]["style"])
                if await tab.evaluate("document.querySelector('dialog')?.open === true"):
                    top = (await cdp.send("DOM.getTopLayerElements"))["nodeIds"]
                    # The document's top layer lists the dialog first and the cursor above it.
                    above_dialog |= len(top) > 1 and str(top[-1]) == shown["agent"]["id"]
            await asyncio.sleep(0.03)

    await expect(tab.get_by_label("Name")).to_have_value("Ada Lovelace")
    await expect(tab.get_by_label("Passphrase")).to_have_value(secret)
    await expect(tab.get_by_label("Plan")).to_have_value("Team")
    assert "Ada Lovelace" in words, words
    assert any(set(text) == {"•"} for text in words if text), "secrets are shown as dots"
    assert not any(secret[:4] in text for text in words)
    assert "translateX" in resting["cursor-x"]["style"]
    box = await tab.get_by_label("Name").bounding_box()
    assert box is not None
    assert any(f"width: {box['width'] + 8:g}px" in style for style in outlines), outlines
    assert above_dialog, "the cursor is visible over the page's own dialog"
    assert not any("Stop the BROWSKI task" in text for text in observed), (
        "the agent must not see its own Stop key"
    )
    assert await tab.locator("#browski-page-activity").count() == 0
