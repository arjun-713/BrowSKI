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
from typing import Any, Protocol, Self, cast
from urllib.parse import urldefrag, urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from browser_agent.engines.browser_use_runtime import is_http_url
from browser_agent.engines.fast_contract import (
    Candidate,
    FastDecisionProvider,
    FastObservation,
    Operation,
    build_request,
)

logger = logging.getLogger(__name__)

MAX_STOPS = 25
_MAX_PAGES = 80
# One step may not hold the task for longer; the result says where to continue.
_VISIT_SECONDS = 90.0
_MAX_CANDIDATES = 120
_MAX_TEXT_CHARS = 50_000
_MAX_PAGE_TEXT_CHARS = 12_000
_SETTLE_POLL_SECONDS = 0.25
_SETTLE_SECONDS = 6.0
_SELECTOR = "a[href],button,[role=button],[role=link],[role=tab],[role=menuitem]"

VISIT_PAGES_DESCRIPTION = (
    "Visit up to 25 pages in one step and get the text of all of them at once. This is the "
    "fastest and cheapest way to go through pagination, a list of links or several known "
    "addresses, so use it instead of clicking or navigating page by page. Each stop is "
    "either the visible text of a link or button on the page reached so far, or a full "
    'http(s) address. Examples: ["Mystery", "next", "next"] or ["https://a.example/1", '
    '"https://a.example/2"]. The current page is included in the text. The text is shown '
    "once but kept: use tabulate_pages, rank_values or recall_pages for it afterwards and "
    "never visit a page twice to re-read it. all_pages also opens every following page of "
    "each stop (its next links) to the end of the list; without stops it does so for the "
    "current page. Set read_pages to false when code will read the pages. It stops and "
    "says so when a link is missing or a click changes nothing. Not for typing, choosing "
    "options, submitting or buying."
)

_LIST_TARGETS = """() => {
    const label = e => (e.getAttribute('aria-label') || e.innerText || e.title ||
        (e.querySelector('img[alt]') || {}).alt || '').replace(/\\s+/g, ' ').trim();
    return JSON.stringify(Array.from(document.querySelectorAll('%s')).slice(0, 3000)
        .map((e, position) => ({position, label: label(e).slice(0, 200),
            role: e.getAttribute('role') || (e.tagName === 'A' ? 'link' : 'button'),
            href: e.href || '', rel: e.rel || '',
            usable: e.getClientRects().length > 0 && !e.disabled &&
                getComputedStyle(e).visibility !== 'hidden'}))
        .filter(e => e.usable && e.label));
}"""

_READ_PAGE = """() => JSON.stringify({url: location.href, title: document.title,
    ready: document.readyState, text: document.body ? document.body.innerText : ''})"""


class VisitPagesAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stops: list[str] = Field(
        default_factory=list[str],
        max_length=MAX_STOPS,
        description="Link texts or full addresses, in order.",
    )
    read_pages: bool = Field(default=True, description="Return the text of every page reached.")
    all_pages: bool = Field(
        default=False, description="Also open every next page of each stop's list."
    )

    @model_validator(mode="after")
    def has_somewhere_to_go(self) -> Self:
        if not self.stops and not self.all_pages:
            raise ValueError("Give at least one stop, or set all_pages for the current list.")
        return self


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
    rel: str = ""


class PathActions(Protocol):
    """Policy-checked browser actions; each returns an error message or None."""

    async def click(self, backend_node_id: int) -> str | None: ...

    async def open(self, url: str) -> str | None: ...


@dataclass(frozen=True)
class _Arrival:
    name: str
    page: PageText


RecordPage = Callable[[str, str, str], bool]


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


_NEXT_NAMES = (["next"], ["next", "page"], ["older", "posts"])


def _next_page(targets: list[_Target], current: str, visited: set[str]) -> str | None:
    """Address of the following page of a list, or None at its end."""
    marked = [target for target in targets if "next" in target.rel.casefold().split()]
    named = [target for target in targets if _word_list(target.label) in _NEXT_NAMES]
    for target in marked or named:
        address = urldefrag(target.href).url
        same_site = urlsplit(address).netloc == urlsplit(current).netloc
        if is_http_url(address) and same_site and address not in visited:
            return address
    return None


class _Visit:
    """Pages reached by one visit_pages action, within its page and time limits."""

    def __init__(self) -> None:
        self.pages: list[PageText] = []
        self.lines: list[str] = []
        self.addresses: set[str] = set()
        self.reopened = 0
        self._deadline = asyncio.get_running_loop().time() + _VISIT_SECONDS

    def add(self, page: PageText, known: bool) -> None:
        self.pages.append(page)
        self.addresses.add(urldefrag(page.url).url)
        self.reopened += known

    @property
    def limit(self) -> str | None:
        if len(self.pages) >= _MAX_PAGES:
            return f"the limit of {_MAX_PAGES} pages per step was reached"
        if asyncio.get_running_loop().time() >= self._deadline:
            return "the time for one step is used"
        return None


class LocalPathRunner:
    def __init__(self, provider: FastDecisionProvider | None, record_page: RecordPage) -> None:
        self._provider = provider
        self._record_page = record_page
        self._model_failed = False
        self.decisions = 0

    async def aclose(self) -> None:
        if self._provider is not None:
            await self._provider.aclose()

    async def run(self, action: VisitPagesAction, browser: Any, actions: PathActions) -> PathResult:
        visit = _Visit()
        start = await self._settled(browser, None)
        if is_http_url(start.url):
            self._record_page(start.url, start.title, start.text)
            visit.add(start, known=False)
        current, error = start, None
        if action.all_pages and not action.stops:
            current, error = await self._follow_list(start, visit, browser, actions)
        for number, stop in enumerate(action.stops):
            if visit.limit is not None:
                error = f"{visit.limit}; continue with these stops: {action.stops[number:]}"
                break
            arrived, error = await self._go(stop, current, browser, actions)
            if arrived is None:
                break
            current = arrived.page
            visit.add(current, self._record_page(current.url, current.title, current.text))
            visit.lines.append(f"{number + 1}. “{arrived.name}” opened {current.url}")
            if action.all_pages:
                current, error = await self._follow_list(current, visit, browser, actions)
                if error is not None:
                    break
        return self._result(action, visit, error)

    async def _follow_list(
        self, page: PageText, visit: _Visit, browser: Any, actions: PathActions
    ) -> tuple[PageText, str | None]:
        """Open the following pages of a list; an error names the page to continue from."""
        followed = 0
        while True:
            address = _next_page(await _list_targets(browser), page.url, visit.addresses)
            if address is None:
                break
            error = visit.limit or await actions.open(address)
            if error is not None:
                return page, f"{error}; continue this list from {address}"
            page = await self._settled(browser, None)
            visit.add(page, self._record_page(page.url, page.title, page.text))
            visit.addresses.add(address)
            followed += 1
        if followed:
            visit.lines.append(f"   and its {followed} following pages, to the last: {page.url}")
        return page, None

    @staticmethod
    def _result(action: VisitPagesAction, visit: _Visit, error: str | None) -> PathResult:
        lines = list(visit.lines)
        visited = len(visit.pages) - 1
        if error is not None:
            lines.append(f"Stopped: {error}")
        if visit.reopened:
            lines.append(
                f"{visit.reopened} of these pages had already been opened in this task. Their "
                "text is kept: use tabulate_pages, rank_values or recall_pages instead of "
                "visiting them again."
            )
        limit = min(_MAX_PAGE_TEXT_CHARS, _MAX_TEXT_CHARS // max(1, len(visit.pages)))
        texts = [_page_block(page, limit) for page in visit.pages] if action.read_pages else []
        return PathResult(
            summary="\n".join(lines) or "The list has no further page.",
            page_text="\n\n".join(texts),
            visited=visited,
            error=None if visited > 0 else error,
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
                    return current
            elif expired:
                raise RuntimeError("The page could not be read after a click.")
            last = current
            await asyncio.sleep(_SETTLE_POLL_SECONDS)

    async def _choose(self, description: str, page: PageText, browser: Any) -> _Target | None:
        targets = await _list_targets(browser)
        named = _named_match(description, targets)
        if named is not None or not targets or self._provider is None or self._model_failed:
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


async def _list_targets(browser: Any) -> list[_Target]:
    page = await browser.get_current_page()
    raw = json.loads(await page.evaluate(_LIST_TARGETS % _SELECTOR))
    return [
        _Target(int(item["position"]), item["label"], item["role"], item["href"], item["rel"])
        for item in cast(list[dict[str, Any]], raw)
    ]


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
