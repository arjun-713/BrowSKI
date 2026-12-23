"""Official Browser Use Agent with bounded inference, risk approval and outcome checks."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.browser_use_runtime import (
    ManagedBrowser,
    configure_browser_use,
    default_chrome_path,
)
from browser_agent.engines.contracts import CompletionCriteria, EngineResult, EventSink
from browser_agent.engines.general_run import GeneralRun, RunCallbacks
from browser_agent.engines.lifecycle import ApprovalHandler
from browser_agent.engines.task_context import TaskContext

if TYPE_CHECKING:
    from browser_use.browser.session import BrowserSession

    from browser_agent.engines.fast_contract import FastDecisionProvider


class GeneralConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    model: str = "gpt-6-luna"
    allow_paid_api: bool = False
    max_calls: int = Field(default=600, ge=1, le=3000)
    max_steps: int = Field(default=200, ge=1, le=1000)
    # Active time: waiting for approval or while paused is not charged.
    timeout_seconds: int = Field(default=7200, ge=5, le=43200)
    max_failures: int = Field(default=5, ge=1, le=10)
    step_timeout: int = Field(default=180, ge=120, le=600)
    search_engine: Literal["google", "bing", "duckduckgo"] = "google"
    reasoning_effort: Literal["none", "low", "high"] = "low"
    chrome_path: str = Field(default_factory=default_chrome_path)
    headless: bool = True
    # Extra rounds when the judge or the agent itself reports an unfinished result.
    review_rounds: int = Field(default=2, ge=0, le=5)
    # Waits between attempts while OpenAI is unreachable, rate limited or failing.
    outage_delays: tuple[float, ...] = (5, 15, 45, 120, 300)


_STOP_SECONDS = 5


@asynccontextmanager
async def _task_browser(
    config: GeneralConfig, cdp_url: str | None
) -> AsyncGenerator[tuple[BrowserSession, str]]:
    if cdp_url is None:
        async with ManagedBrowser(
            chrome_path=config.chrome_path, headless=config.headless, highlight_elements=False
        ) as owned:
            assert owned.browser is not None
            yield owned.browser, owned.workspace.name
        return
    configure_browser_use()
    from browser_use import BrowserSession

    with tempfile.TemporaryDirectory(prefix="browski-general-") as workspace:
        browser = BrowserSession(
            cdp_url=cdp_url,
            keep_alive=True,
            highlight_elements=False,
            dom_highlight_elements=False,
            enable_default_extensions=False,
            # Never change site permissions in the user's own browser.
            permissions=[],
        )
        try:
            yield browser, workspace
        finally:
            from browser_use.browser.events import BrowserStopEvent

            # With keep_alive and force=False upstream only notifies watchdogs, so
            # background loops (storage-state monitoring) end while the user's
            # browser and tabs stay open. reset then disconnects CDP without a
            # browser close or a storage export through the relay.
            with suppress(Exception):
                await asyncio.wait_for(
                    browser.event_bus.dispatch(BrowserStopEvent(force=False)),
                    timeout=_STOP_SECONDS,
                )
            await browser.reset()
            await browser.event_bus.stop(clear=True, timeout=1)


async def run_general(
    goal: str,
    config: GeneralConfig,
    *,
    api_key: str | None = None,
    cdp_url: str | None = None,
    criteria: CompletionCriteria | None = None,
    event_sink: EventSink | None = None,
    cancel: asyncio.Event | None = None,
    model_transport: httpx.AsyncBaseTransport | None = None,
    before_decision: Callable[[], Awaitable[None]] | None = None,
    approve_action: ApprovalHandler | None = None,
    local_provider: FastDecisionProvider | None = None,
    context: TaskContext | None = None,
) -> EngineResult:
    """Run one controller, with a judge when the caller supplies no outcome checks.

    ``local_provider`` lets the hosted planner delegate runs of clicks to a local model.
    ``context`` carries the files the user attached.
    """
    if not config.allow_paid_api:
        raise ValueError(
            "General needs a generative model; OpenAI requires explicit paid API opt-in."
        )
    if not api_key:
        from browser_agent.engines.product import EngineConfigurationError

        raise EngineConfigurationError("Add your OpenAI API key in Settings to run tasks.")
    if not goal.strip():
        raise ValueError("Task goal must not be empty.")

    task = GeneralRun(
        goal,
        config,
        RunCallbacks(event_sink, cancel, before_decision, approve_action),
        criteria=criteria,
        local_provider=local_provider,
        context=context or TaskContext(),
    )
    async with _task_browser(config, cdp_url) as (browser, workspace):
        await task.run(browser, workspace, api_key, model_transport)
    return await task.result()
