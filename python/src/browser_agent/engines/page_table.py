"""Answer from every page opened in a task without reopening or remembering it.

On long tasks the model reads a page once and loses its figures when older steps are
summarized; live, it reopened the same 50 pages four times. Code keeps the page text,
so tables and lookups come from that text rather than from the model's memory.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.page_lists import (
    PAGE_OF,
    ListKey,
    PageLines,
    list_key,
    list_title,
    pages_in_scope,
)
from browser_agent.engines.page_values import unit_values

_MAX_ROWS = 300
_MAX_TABLE_CHARS = 24_000
_MAX_MATCHES = 60
_MAX_RECALL_CHARS = 16_000
_MAX_LINE_CHARS = 240
_MAX_COUNTED_PAGES = 100
_MAX_LEFT_OUT = 10

_TITLE_SEPARATOR = re.compile(r"\s+[|–—·:-]\s+")

Pick = Literal["first", "lowest", "highest", "count", "total", "mentions"]

TABULATE_PAGES_DESCRIPTION = (
    "Build a table in code from the pages already opened in this task: one row per page, "
    "with the pages of one paginated list joined into one row. Always use it when the task "
    "asks for the same facts about many pages, categories, products or people; never copy "
    "such facts one by one. Each column takes the numbers next to a unit, the text directly "
    "before or after the number, and picks the first, lowest, highest, count or total. The "
    "pick mentions instead counts the lines containing the unit as plain text. "
    'Example: columns [{"unit": "results", "pick": "first"}, {"unit": "£", "pick": '
    '"lowest"}] and page_contains "/category/". It adds column sums and marks lists that '
    "were not opened to the end. Open the pages first with visit_pages."
)
RECALL_PAGES_DESCRIPTION = (
    "Find text on the pages already opened in this task, with the lines around it, and count "
    "exactly how many lines contain it in all and per page. Always use it for how many times "
    "or how many items name something, such as the articles by one author. The text "
    "of every opened page is kept, so use this instead of opening a page again to re-read a "
    "fact. page_contains limits it to pages whose address contains that text."
)


class TableColumn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str = Field(min_length=1, max_length=40)
    pick: Pick = "first"


class TabulatePagesAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    columns: list[TableColumn] = Field(min_length=1, max_length=6)
    page_contains: str = Field(default="", max_length=300)


class RecallPagesAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=200)
    page_contains: str = Field(default="", max_length=300)


@dataclass
class _Group:
    """One subject: a page, or all opened pages of one paginated list."""

    title: str
    pages: list[PageLines] = field(default_factory=list[PageLines])

    def missing_pages(self) -> str | None:
        opened: set[int] = set()
        last = 0
        for page in self.pages:
            for match in PAGE_OF.finditer(" ".join(page.lines)):
                opened.add(int(match[1]))
                last = max(last, int(match[2]))
        if len(opened) >= last:
            return None
        return f"only {len(opened)} of {last} opened"


def _mentions(page: PageLines, text: str) -> list[int]:
    wanted = " ".join(text.casefold().split())
    return [position for position, line in enumerate(page.lines) if wanted in line.casefold()]


_PICKS: dict[Pick, Callable[[list[float]], float]] = {
    "first": lambda numbers: numbers[0],
    "lowest": min,
    "highest": max,
    "count": lambda numbers: float(len(numbers)),
    "total": sum,
}


def _groups(pages: Iterable[PageLines], page_contains: str) -> list[_Group]:
    groups: OrderedDict[ListKey, _Group] = OrderedDict()
    for page in pages_in_scope(pages, page_contains)[0]:
        groups.setdefault(list_key(page), _Group(list_title(page) or page.url)).pages.append(page)
    return list(groups.values())


def _row_names(groups: list[_Group]) -> list[str]:
    """Titles without the site name they all end with; addresses tell equal ones apart."""
    parts = [_TITLE_SEPARATOR.split(group.title) for group in groups]
    while len(parts) > 1 and all(len(p) > 1 for p in parts) and len({p[-1] for p in parts}) == 1:
        parts = [p[:-1] for p in parts]
    names = [" - ".join(p).replace("|", "/")[:120] for p in parts]
    repeated = {name for name, uses in Counter(names).items() if uses > 1}
    return [
        f"{name} ({urlsplit(group.pages[0].url).path})" if name in repeated else name
        for name, group in zip(names, groups, strict=True)
    ]


def _number(value: float) -> str:
    return f"{value:.0f}" if value == int(value) else f"{value:.2f}"


def tabulate_pages(action: TabulatePagesAction, pages: Iterable[PageLines]) -> str:
    groups = _groups(pages, action.page_contains)
    if not groups:
        return "No opened page has an address containing that text. Open the pages first."
    headers = [f"{column.unit.strip()} ({column.pick})" for column in action.columns]
    sums = [0.0] * len(action.columns)
    unfinished = 0
    rows: list[str] = []
    names = _row_names(groups)
    for name, group in zip(names[:_MAX_ROWS], groups, strict=False):
        cells: list[str] = []
        for position, column in enumerate(action.columns):
            if column.pick == "mentions":
                mentions = sum(len(_mentions(page, column.unit)) for page in group.pages)
                sums[position] += mentions
                cells.append(str(mentions))
                continue
            numbers = [v.number for page in group.pages for v in unit_values(page, column.unit)]
            if not numbers:
                cells.append("not found")
                continue
            picked = _PICKS[column.pick](numbers)
            sums[position] += picked
            cells.append(_number(picked))
        missing = group.missing_pages()
        unfinished += missing is not None
        rows.append(f"| {name} | {' | '.join(cells)} | {missing or len(group.pages)} |")
    lines = [
        f"{len(groups)} rows computed by code from the opened pages.",
        *(
            [f"{unfinished} lists were not opened to the end, so their values may be wrong: "
             "open them with visit_pages and all_pages, then build the table again."]
            if unfinished
            else []
        ),
        f"| Page | {' | '.join(headers)} | Pages |",
        "|---" * (len(headers) + 2) + "|",
        *rows,
        "Column sums: " + ", ".join(
            f"{header} = {_number(total)}" for header, total in zip(headers, sums, strict=True)
        ),
    ]  # fmt: skip
    if len(groups) > _MAX_ROWS:
        lines.append(f"Only the first {_MAX_ROWS} rows are shown; narrow page_contains.")
    return "\n".join(lines)[:_MAX_TABLE_CHARS]


def recall_pages(action: RecallPagesAction, pages: Iterable[PageLines]) -> tuple[str, str]:
    """An exact count of the lines containing a text, and those lines with their context."""
    searched, others = pages_in_scope(pages, action.page_contains)
    counts: list[str] = []
    blocks: list[str] = []
    total = shown = 0
    for page in searched:
        found = _mentions(page, action.text)
        if not found:
            continue
        total += len(found)
        counts.append(f"- {page.url}: {len(found)}")
        blocks.append(f"{page.url} ({page.title[:120]})")
        for position in found[: _MAX_MATCHES - shown]:
            nearby = page.lines[max(0, position - 1) : position + 2]
            blocks.append("- " + " | ".join(text[:_MAX_LINE_CHARS] for text in nearby))
            shown += 1
    if not total:
        count = f"“{action.text}” is on none of the {len(searched)} opened pages searched."
        return count, count + " Try a shorter text."
    count = "\n".join(
        [
            f"{total} lines contain “{action.text}”, on {len(counts)} of the {len(searched)} "
            "different opened pages searched. Lines per page:",
            *counts[:_MAX_COUNTED_PAGES],
        ]
    )
    if left_out := [
        (page.url, len(found)) for page in others if (found := _mentions(page, action.text))
    ]:
        where = ", ".join(f"{url} ({number})" for url, number in left_out[:_MAX_LEFT_OUT])
        count += (
            f"\nNOT counted, because page_contains leaves these pages out: {where}. If they belong "
            "to the question, search again without page_contains."
        )
    title = f"Those lines with their neighbours ({shown} shown):"
    return count, "\n".join([count, title, *blocks])[:_MAX_RECALL_CHARS]
