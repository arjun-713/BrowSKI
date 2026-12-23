"""Which opened pages belong together, decided by code from their addresses and titles.

A live answer counted 7 of 10 quotes because the agent searched addresses containing
"/page/" and the first page of that list is "/". Pages of one paginated list are
therefore always taken together.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit

PAGE_OF = re.compile(r"\bpage\s+(\d{1,4})\s+of\s+(\d{1,4})\b", re.IGNORECASE)
_PAGE_NUMBER = re.compile(r"\(?\bpage\s+\d+(?:\s+of\s+\d+)?\)?", re.IGNORECASE)
_INDEX_PATH = re.compile(r"/(?:index|default)\.\w+$", re.IGNORECASE)
_PAGE_PATH = re.compile(r"/(?:page|p)[-_/]?\d+(?:\.\w+)?/?$", re.IGNORECASE)
_PAGE_QUERY = frozenset({"page", "p", "pg", "paged", "start", "offset"})

# The address without its page number, and the title without it.
ListKey = tuple[str, str]


@dataclass(frozen=True)
class PageLines:
    url: str
    lines: list[str]
    title: str = ""


def _list_address(page: PageLines) -> str:
    """The address without its page number, equal for all pages of one list."""
    parts = urlsplit(page.url)
    path = _PAGE_PATH.sub("/", _INDEX_PATH.sub("/", parts.path)).rstrip("/")
    folder, _, name = path.rpartition("/")
    if name and PAGE_OF.search(" ".join(page.lines)):
        path = f"{folder}/{re.sub(r'[0-9]+', '#', name)}"
    query = [item for item in parse_qsl(parts.query) if item[0].casefold() not in _PAGE_QUERY]
    return f"{parts.netloc}{path}?{urlencode(query)}"


def list_title(page: PageLines) -> str:
    return " ".join(_PAGE_NUMBER.sub(" ", page.title).split()).strip(" |–—·:-")


def list_key(page: PageLines) -> ListKey:
    """Equal for all pages of one list.

    Some sites give every page one title, so the title alone does not identify a list.
    """
    return _list_address(page), list_title(page)


def pages_in_scope(
    pages: Iterable[PageLines], page_contains: str
) -> tuple[list[PageLines], list[PageLines]]:
    """Pages whose address contains the text, with the rest of their lists; and the others.

    "/list" and "/list/page/1" are often the same page, so equal pages count once.
    """
    distinct: OrderedDict[tuple[str, int], PageLines] = OrderedDict()
    wanted: set[ListKey] = set()
    for page in pages:
        distinct.setdefault((urlsplit(page.url).netloc, hash(tuple(page.lines))), page)
        if page_contains.casefold() in page.url.casefold():
            wanted.add(list_key(page))
    included = [page for page in distinct.values() if list_key(page) in wanted]
    others = [page for page in distinct.values() if list_key(page) not in wanted]
    return included, others
