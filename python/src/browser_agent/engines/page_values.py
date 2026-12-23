"""Rank, filter, count and total numbers on observed pages by code.

Language models miss entries when they scan long lists by eye, and a judge reading the
same text repeats the mistake. Comparing many values is therefore not left to a model.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.page_lists import PageLines, pages_in_scope

_NUMBER = "\\d(?:[\\d.,\u00a0\u2009\u202f]*\\d)?"
_CONTEXT_LINES = 3
_CONTEXT_CHARS = 200
_MAX_FILTERED = 100

RANK_VALUES_DESCRIPTION = (
    "Find every number with a given unit on the pages already opened in this task and let "
    "code sort, filter, count and total them. Always use it for the cheapest, most "
    "expensive, highest, lowest, above/below, how many or total of more than about ten "
    "values: reading long lists by eye misses entries. unit is the text directly before "
    'or after the number, such as "£", "$", "points" or "km". page_contains limits it to '
    "pages whose address contains that text, for example one category. Open every page of "
    "the list first; the result says which pages were counted."
)


class RankValuesAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str = Field(min_length=1, max_length=40)
    page_contains: str = Field(default="", max_length=300)
    at_least: float | None = Field(default=None, description="Only values from this number up.")
    at_most: float | None = Field(default=None, description="Only values up to this number.")
    count: int = Field(default=5, ge=1, le=25, description="Entries shown at each end.")


@dataclass(frozen=True)
class PageValue:
    number: float
    context: str


def parse_number(text: str) -> float | None:
    """Read 1,234.56, 1.234,56, 1,00,000 and 12,50 by their separators."""
    text = re.sub("[\u00a0\u2009\u202f]", "", text)
    comma, dot = text.rfind(","), text.rfind(".")
    if comma >= 0 and dot >= 0:
        thousands, decimal = (".", ",") if comma > dot else (",", ".")
    elif comma >= 0:
        is_decimal = text.count(",") == 1 and len(text) - comma - 1 <= 2
        thousands, decimal = (".", ",") if is_decimal else (",", ".")
    else:
        thousands, decimal = (".", ",") if text.count(".") > 1 else (",", ".")
    try:
        return float(text.replace(thousands, "").replace(decimal, "."))
    except ValueError:
        return None


def _unit_pattern(unit: str) -> re.Pattern[str]:
    unit = unit.strip()
    # "km" must be a whole word, but "$" also counts in "US$12".
    start = r"(?<!\w)" if unit[:1].isalnum() else ""
    # Pages write "1 result" and "20 results", whichever form was asked for.
    plural = "s?" if unit[-1:].isalpha() else ""
    if plural and len(unit) > 3 and unit.casefold().endswith("s"):
        unit = unit[:-1]
    unit = re.escape(unit)
    return re.compile(
        rf"{start}{unit}{plural}[\s:]*(?P<after>{_NUMBER})"
        rf"|(?<![\w.,])(?P<before>{_NUMBER})\s*{unit}{plural}(?!\w)",
        re.IGNORECASE,
    )


def unit_values(page: PageLines, unit: str) -> Iterable[PageValue]:
    """Every number next to the unit, in page order."""
    pattern = _unit_pattern(unit)
    for position, line in enumerate(page.lines):
        for match in pattern.finditer(line):
            number = parse_number(match["before"] or match["after"])
            if number is not None:
                # The name of an item normally precedes its value.
                nearby = page.lines[max(0, position - _CONTEXT_LINES) : position]
                context = " | ".join([*nearby, line[: _CONTEXT_CHARS // 2]])[-_CONTEXT_CHARS:]
                yield PageValue(number, context)


def _listing(title: str, values: list[PageValue]) -> list[str]:
    return [title, *(f"- {value.number:g} — {value.context}" for value in values)]


def rank_values(action: RankValuesAction, pages: Iterable[PageLines]) -> str:
    counted: list[str] = []
    found: list[PageValue] = []
    for page in pages_in_scope(pages, action.page_contains)[0]:
        values = list(unit_values(page, action.unit))
        if values:
            counted.append(f"- {page.url}: {len(values)}")
            found.extend(values)
    if not found:
        return (
            f"No number with the unit “{action.unit}” is on the opened pages"
            + (f" matching “{action.page_contains}”" if action.page_contains else "")
            + ". Check the unit and page_contains, or open the pages first."
        )
    lines = [
        f"{len(found)} values with “{action.unit}” on {len(counted)} pages "
        f"(total {sum(value.number for value in found):.2f}). A page can show unrelated or "
        "repeated values, so check the item text. Values per page:",
        *counted,
    ]
    found.sort(key=lambda value: value.number)
    if action.at_least is not None or action.at_most is not None:
        low = action.at_least if action.at_least is not None else float("-inf")
        high = action.at_most if action.at_most is not None else float("inf")
        matching = [value for value in found if low <= value.number <= high]
        shown = matching[:_MAX_FILTERED]
        title = f"{len(matching)} values in the requested range, lowest first"
        lines += _listing(f"{title} ({len(shown)} shown):", shown)
    else:
        lines += _listing("Lowest:", found[: action.count])
        lines += _listing("Highest:", found[::-1][: action.count])
    return "\n".join(lines)
