"""Visit several pages in one hosted decision, using the local Laya model to find links.

The hosted planner names each click in words; Laya only ranks the links and buttons
that are on the page. Every click still goes through General's normal action policy.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.browser_use_runtime import is_http_url
from browser_agent.engines.fast_contract import (
    Candidate,
    FastDecisionProvider,
    FastObservation,
    Operation,
    build_request,
)

logger = logging.getLogger(__name__)

MAX_STOPS = 12
_MAX_CANDIDATES = 120
_MAX_TEXT_CHARS = 50_000
_MAX_PAGE_TEXT_CHARS = 12_000
_SETTLE_POLL_SECONDS = 0.25
_SETTLE_SECONDS = 6.0
_SELECTOR = "a[href],button,[role=button],[role=link],[role=tab],[role=menuitem]"

VISIT_PAGES_DESCRIPTION = (
    "Visit up to 12 pages in one step and get the text of all of them at once. This is the "
    "fastest and cheapest way to go through pagination, a list of links or several known "
    "addresses, so use it instead of clicking or navigating page by page. Each stop is "
    "either the visible text of a link or button on the page reached so far, or a full "
    'http(s) address. Examples: ["Mystery", "next", "next"] or ["https://a.example/1", '
    '"https://a.example/2"]. The current page is included in the text. The text is shown '
    "once, so record what you need immediately. It stops and says so when a link is "
    "missing or a click changes nothing. Not for typing, choosing options, submitting or "
    "buying."
)

_LIST_TARGETS = """() => {
    const label = e => (e.getAttribute('aria-label') || e.innerText || e.title ||
        (e.querySelector('img[alt]') || {}).alt || '').replace(/\\s+/g, ' ').trim();
    return JSON.stringify(Array.from(document.querySelectorAll('%s')).slice(0, 3000)
        .map((e, position) => ({position, label: label(e).slice(0, 200),
            role: e.getAttribute('role') || (e.tagName === 'A' ? 'link' : 'button'),
            href: e.href || '',
            usable: e.getClientRects().length > 0 && !e.disabled &&
                getComputedStyle(e).visibility !== 'hidden'}))
        .filter(e => e.usable && e.label));
}"""

_READ_PAGE = """() => JSON.stringify({url: location.href, title: document.title,
    ready: document.readyState, text: document.body ? document.body.innerText : ''})"""


class VisitPagesAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stops: list[str] = Field(
        min_length=1,
        max_length=MAX_STOPS,
        description="Link texts or full addresses, in order.",
    )
    read_pages: bool = Field(default=True, description="Return the text of every page reached.")


class PageText(BaseModel):
    model_config = ConfigDict(extra="ignore")
    url: str
    title: str
    ready: str
    text: str


@dataclass(frozen=True)
class PathResult:
    summary: str
    page_text: str
    visited: int
    error: str | None = None


@dataclass(frozen=True)
class _Target:
    position: int
    label: str
    role: str
    href: str


class PathActions(Protocol):
    """Policy-checked browser actions; each returns an error message or None."""

    async def click(self, backend_node_id: int) -> str | None: ...

    async def open(self, url: str) -> str | None: ...


@dataclass(frozen=True)
class _Arrival:
    name: str
    page: PageText


RecordPage = Callable[[str, str, str], None]


async def read_page_text(page: Any) -> PageText:
    return PageText.model_validate_json(await page.evaluate(_READ_PAGE))


def _word_list(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def _words(text: str) -> set[str]:
    return set(_word_list(text))


def _same_place(matches: list[_Target]) -> bool:
    destinations = {target.href for target in matches}
    return len(matches) == 1 or (len(destinations) == 1 and destinations != {""})


def _named_match(description: str, targets: list[_Target]) -> _Target | None:
    """The only link its words can mean needs no model decision.

    Arrows and punctuation do not count, so "next" names "Next →". The same name
    beats a longer one that contains it; two different destinations stay undecided.
    """
    wanted = _word_list(description)
    if not wanted:
        same = [target for target in targets if target.label == description.strip()]
        return same[0] if same and _same_place(same) else None
    same = [target for target in targets if _word_list(target.label) == wanted]
    matches = same or [t for t in targets if set(wanted) <= _words(t.label)]
    return matches[0] if matches and _same_place(matches) else None


def _shortlist(description: str, targets: list[_Target]) -> list[_Target]:
    """Keep the best lexical matches, then page order, within the decision contract."""
    wanted = _words(description)
    ranked = sorted(
        targets, key=lambda target: (-len(wanted & _words(target.label)), target.position)
    )
    return sorted(ranked[:_MAX_CANDIDATES], key=lambda target: target.position)


class LocalPathRunner:
    def __init__(self, provider: FastDecisionProvider, record_page: RecordPage) -> None:
        self._provider = provider
        self._record_page = record_page
        self._model_failed = False
        self.decisions = 0

    async def aclose(self) -> None:
        await self._provider.aclose()

    async def run(self, action: VisitPagesAction, browser: Any, actions: PathActions) -> PathResult:
        lines: list[str] = []
        texts: list[str] = []
        page_limit = min(_MAX_PAGE_TEXT_CHARS, _MAX_TEXT_CHARS // (len(action.stops) + 1))
        before = await self._settled(browser, None)
        if action.read_pages and is_http_url(before.url):
            texts.append(_page_block(before, page_limit))
        error: str | None = None
        for stop in action.stops:
            arrived, error = await self._go(stop, before, browser, actions)
            if arrived is None:
                break
            lines.append(f"{len(lines) + 1}. “{arrived.name}” opened {arrived.page.url}")
            before = arrived.page
            if action.read_pages:
                texts.append(_page_block(before, page_limit))
        if error is not None:
            lines.append(f"Stopped: {error}")
        visited = len(lines) - (error is not None)
        return PathResult(
            summary="\n".join(lines),
            page_text="\n\n".join(texts),
            visited=visited,
            error=None if visited else error,
        )

    async def _go(
        self, stop: str, before: PageText, browser: Any, actions: PathActions
    ) -> tuple[_Arrival | None, str | None]:
        """Reach one stop; exactly one of the results is set."""
        if is_http_url(stop):
            error = await actions.open(stop)
            if error is not None:
                return None, error
            return _Arrival(stop, await self._settled(browser, None)), None
        target = await self._choose(stop, before, browser)
        if target is None:
            return None, f"No link or button matching “{stop}” is on {before.url}."
        node = await _backend_node(browser, target)
        if node is None:
            return None, f"“{target.label}” changed before it could be clicked."
        error = await actions.click(node)
        if error is not None:
            return None, error
        after = await self._settled(browser, before)
        if (after.url, after.text) == (before.url, before.text):
            return None, f"Clicking “{target.label}” did not change the page."
        return _Arrival(target.label, after), None

    async def _settled(self, browser: Any, previous: PageText | None) -> PageText:
        """Wait a bounded time for a changed, loaded page with stable text."""
        deadline = asyncio.get_running_loop().time() + _SETTLE_SECONDS
        last: PageText | None = None
        while True:
            page = await browser.get_current_page()
            if page is None:
                raise RuntimeError("The task has no open page.")
            try:
                current = await read_page_text(page)
            except Exception:
                # A navigation can replace the document during the read.
                current = None
            expired = asyncio.get_running_loop().time() >= deadline
            if current is not None:
                changed = previous is None or (current.url, current.text) != (
                    previous.url,
                    previous.text,
                )
                stable = last is not None and last == current and current.ready != "loading"
                if (changed and stable) or expired:
                    self._record_page(current.url, current.title, current.text)
                    return current
            elif expired:
                raise RuntimeError("The page could not be read after a click.")
            last = current
            await asyncio.sleep(_SETTLE_POLL_SECONDS)

    async def _choose(self, description: str, page: PageText, browser: Any) -> _Target | None:
        current = await browser.get_current_page()
        raw = json.loads(await current.evaluate(_LIST_TARGETS % _SELECTOR))
        targets = [
            _Target(int(item["position"]), item["label"], item["role"], item["href"])
            for item in cast(list[dict[str, Any]], raw)
        ]
        named = _named_match(description, targets)
        if named is not None or not targets or self._model_failed:
            return named
        shortlist = {f"n{target.position}": target for target in _shortlist(description, targets)}
        observation = FastObservation(
            id=page.url,
            url=page.url,
            title=page.title,
            text="",
            candidates=tuple(
                Candidate(
                    id=identity,
                    operation=Operation.CLICK,
                    label=target.label,
                    role=target.role[:40],
                    href=target.href[:300] if is_http_url(target.href) else "",
                )
                for identity, target in shortlist.items()
            ),
        )
        try:
            decision = await self._provider.predict(
                build_request(f"Click: {description}", observation, allow_done=False)
            )
        except (RuntimeError, ValueError, OSError) as error:
            # A model that cannot run would cost its full start-up time on every stop.
            self._model_failed = True
            logger.warning("Local link choice is off for this task: %s", type(error).__name__)
            return None
        self.decisions += 1
        if decision.operation is not Operation.CLICK or decision.candidate_id is None:
            return None
        chosen = shortlist[decision.candidate_id]
        # Laya reports about 0.9 confidence whether it is right or wrong, so a choice
        # must also share a word with the request before it may act.
        described = _words(description)
        return chosen if described & (_words(chosen.label) | _words(chosen.href)) else None


def _page_block(page: PageText, limit: int) -> str:
    text = page.text.strip()
    note = "\n[page text cut; use extract for the rest]" if len(text) > limit else ""
    return f"<page url={json.dumps(page.url)}>\n{text[:limit]}{note}\n</page>"


async def _backend_node(browser: Any, target: _Target) -> int | None:
    """Resolve the listed element, refusing it when the page changed underneath."""
    page = await browser.get_current_page()
    session_id = await page.session_id
    send = browser.cdp_client.send
    result = await send.Runtime.evaluate(
        params={
            "expression": f"(() => {{ const e = document.querySelectorAll('{_SELECTOR}')"
            f"[{target.position}]; if (!e || (e.href || '') !== {json.dumps(target.href)}) "
            "return null; e.scrollIntoView({block: 'center'}); return e; })()",
            "returnByValue": False,
        },
        session_id=session_id,
    )
    object_id = result.get("result", {}).get("objectId")
    if not object_id:
        return None
    try:
        described = await send.DOM.describeNode(
            params={"objectId": object_id}, session_id=session_id
        )
        return int(described["node"]["backendNodeId"])
    finally:
        await send.Runtime.releaseObject(params={"objectId": object_id}, session_id=session_id)
