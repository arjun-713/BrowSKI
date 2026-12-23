"""Configure a product exactly: choose options by name or by lowest price, and prove it.

Each choice is made on the real control, read back from the page and tied to the prices
that changed with it. The model decides what the user wants; code does the comparing.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.option_scan import (
    OptionGroup,
    OptionPage,
    ScannedOption,
    press_option,
    scan_options,
)
from browser_agent.engines.page_values import parse_number

CHEAPEST = "cheapest"
_MAX_CHOICES = 20
_MAX_TRIALS = 10
_ACTION_SECONDS = 90.0
_SETTLE_SECONDS = 8.0
# Prices are often fetched after the option already looks chosen.
_QUIET_SECONDS = 1.4
_TRIAL_QUIET_SECONDS = 2.5
_POLL_SECONDS = 0.35
_MAX_OPTIONS_SHOWN = 25
_MAX_GROUPS_SHOWN = 30
_MAX_PRICES_SHOWN = 14
_OPTION_CHARS = 110
_MAX_CLOSED_SHOWN = 12
_MAX_RECORD_CHARS = 4_000

PRODUCT_OPTIONS_DESCRIPTION = (
    "Read and set the options of a product or configuration page: model, colour, size, "
    "memory, storage, delivery, protection plans and so on. Always use it there instead of "
    "scrolling or clicking options. Without choices it lists every option group, what is "
    "chosen and the page's prices. With choices it sets them in order, checks each on the "
    "page and returns the updated list and the prices that changed. Give group as the "
    'group title and option as its text, or "cheapest" to let code compare the prices, for '
    'example {"choices": [{"group": "Storage", "option": "512GB"}, {"group": "Colour", '
    '"option": "cheapest"}]}. Groups often open one after another: call it again until '
    "every group has a choice. It never adds to a basket or buys."
)

_CURRENCY = r"(?:[$€£₹¥₩₽₺₫฿₪₱]|\b(?:USD|EUR|INR|GBP|CHF|CAD|AUD|SEK|NOK|DKK|PLN|Rs\.?|kr)|zł)"
_NUMBER = r"\d(?:[\d.,\u00a0\u202f]*\d)?"
_AMOUNT = re.compile(
    rf"(?P<sign>[+\-−–]?)\s*(?:{_CURRENCY}\s*(?P<after>{_NUMBER})"
    rf"|(?P<before>{_NUMBER})\s*{_CURRENCY})",
    re.IGNORECASE,
)
_PER_MONTH = re.compile(r"^[\s*]*(?:/|per|a|p\.?)\s*(?:mo|month|m\b)|^\s*(?:pm|monthly)\b", re.I)
_SAVING_BEFORE = re.compile(r"\b(?:save|savings|cashback|credit|discount|get|earn|up to)\W*$", re.I)
_SAVING_AFTER = re.compile(
    r"^\W{0,3}(?:[^\w]*[\d.,]+)?\s*(?:off|credit|cashback|savings|discount)\b", re.I
)
# A reference price, unless it is the only one: Apple India labels its price "MRP".
_REFERENCE = re.compile(r"\b(?:mrp|was|list price|instead of|rrp)\W*$", re.IGNORECASE)
_NOTE_MARK = re.compile(r"\s*\bFootnote\s+\S{1,2}(?=\s|$)", re.IGNORECASE)
_FREE = re.compile(r"\b(?:included|free|no extra cost)\b|^\s*(?:no|none|without)\b", re.IGNORECASE)


class OptionChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group: str = Field(default="", max_length=160, description="Title of the option group.")
    option: str = Field(min_length=1, max_length=200, description='Option text or "cheapest".')


class ProductOptionsAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choices: list[OptionChoice] = Field(default_factory=list[OptionChoice], max_length=_MAX_CHOICES)


@dataclass(frozen=True)
class OptionsResult:
    summary: str
    # What was chosen and the prices beside it, kept after older steps are summarized.
    record: str
    changed: int
    error: str | None = None


class ChoiceError(ValueError):
    """A choice that could not be made, explained for the agent."""


Refusal = Callable[[OptionGroup, ScannedOption], str | None]


_UNIT_GAP = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s+(?=(?:gb|tb|mb|cm|mm|in|inch|kg|g|ml|l|w|hz|mah)\b)"
)


def _normal(text: str) -> str:
    # "512 GB" and "512GB" are the same option.
    return _UNIT_GAP.sub(r"\1", " ".join(text.casefold().split()))


def _words(text: str) -> set[str]:
    return set(re.findall(r"[\w.+]*\w", _normal(text)))


def _match(wanted: str, texts: list[tuple[str, str]]) -> list[int]:
    """Positions whose (name, full text) fit best: exact, then by start, then by words."""
    goal, goal_words = _normal(wanted), _words(wanted)
    tests: tuple[Callable[[str, str], bool], ...] = (
        lambda name, text: goal in (_normal(name), _normal(text)),
        lambda name, _: _normal(name).startswith(goal),
        lambda name, _: bool(goal_words) and goal_words <= _words(name),
        lambda _, text: bool(goal_words) and goal_words <= _words(text),
    )
    for test in tests:
        found = [position for position, (name, text) in enumerate(texts) if test(name, text)]
        if found:
            return found
    return []


def _quoted(texts: list[str]) -> str:
    return ", ".join(f"“{text[:80]}”" for text in texts[:12])


def _is_closed_section(group: OptionGroup) -> bool:
    """A collapsed part of the configurator: real controls with a standard choice made."""
    return (
        not group.shown
        and group.native
        and group.kind == "one"
        and len(group.options) > 1
        and any(option.chosen for option in group.options)
    )


def _find_group(page: OptionPage, choice: OptionChoice) -> int:
    titles = [(group.title, group.title) for group in page.groups]
    shown = [n for n, group in enumerate(page.groups) if group.shown or _is_closed_section(group)]
    if choice.group:
        matches = [position for position in _match(choice.group, titles) if position in shown]
        if len(matches) > 1 and choice.option.casefold() != CHEAPEST:
            holding = [m for m in matches if _find_options(page.groups[m], choice.option)]
            matches = holding or matches
    else:
        matches = [m for m in shown if _find_options(page.groups[m], choice.option)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        waiting = [group for group in page.groups if not group.shown and group.native]
        if choice.group and _match(choice.group, [(g.title, g.title) for g in waiting]):
            open_first = _undecided(page.groups) or ["the groups above it"]
            raise ChoiceError(
                f"“{choice.group}” is not open yet. Choose first: {_quoted(open_first)}."
            )
        available = _quoted([page.groups[position].title for position in shown])
        raise ChoiceError(f"No option group fits “{choice.group or choice.option}”: {available}.")
    raise ChoiceError(
        f"“{choice.group or choice.option}” fits several groups; use the full title: "
        f"{_quoted([page.groups[match].title for match in matches])}."
    )


def _undecided(groups: list[OptionGroup]) -> list[str]:
    return [g.title for g in groups if g.shown and g.kind == "one" and not _chosen_names(g)]


def _find_options(group: OptionGroup, wanted: str) -> list[int]:
    return _match(wanted, [(option.name, option.text) for option in group.options])


def _find_option(group: OptionGroup, wanted: str) -> int:
    matches = _find_options(group, wanted)
    if len(matches) > 1:
        matches = [m for m in matches if not group.options[m].disabled] or matches
    if len(matches) == 1:
        return matches[0]
    problem = "fits several options" if matches else "is not an option"
    names = [group.options[m].text for m in matches] or [o.name for o in group.options]
    raise ChoiceError(f"“{wanted}” {problem} of “{group.title}”: {_quoted(names)}.")


def amounts(text: str) -> list[tuple[str, float]]:
    """Outright prices as (sign, number); monthly rates, savings and old prices are left out."""
    found: list[tuple[str, float]] = []
    reference: list[tuple[str, float]] = []
    for match in _AMOUNT.finditer(text):
        before, after = text[: match.start()], text[match.end() :]
        number = parse_number(match["after"] or match["before"])
        if (
            number is None
            or _PER_MONTH.match(after)
            or _SAVING_BEFORE.search(before)
            or _SAVING_AFTER.match(after)
        ):
            continue
        sign = "-" if match["sign"] and match["sign"] in "−–-" else match["sign"]
        (reference if _REFERENCE.search(before) else found).append((sign, number))
    return found or reference


def option_prices(group: OptionGroup) -> dict[int, float] | None:
    """Comparable printed prices of the available options, or None when none is printed.

    Beside extra charges ("+ $20") an option without a price costs nothing extra. Beside
    full prices it is left out: stores drop the price of what they cannot sell.
    """
    open_options = [n for n, option in enumerate(group.options) if not option.disabled]
    printed = {n: amounts(group.options[n].text) for n in open_options}
    relative = any(sign for prices in printed.values() for sign, _ in prices[:1])
    result: dict[int, float] = {}
    for number, prices in printed.items():
        if prices:
            sign, amount = prices[0]
            result[number] = -amount if sign == "-" else amount
        elif relative or _FREE.search(group.options[number].text):
            result[number] = 0.0
    return result if any(printed.values()) else None


def _totals(page: OptionPage) -> dict[str, float]:
    """The outright price at each place outside the options."""
    totals: dict[str, float] = {}
    for price in page.prices:
        if found := amounts(price.context) or amounts(price.text):
            totals.setdefault(price.place, found[0][1])
    return totals


def compare_trials(trials: dict[int, dict[str, float]]) -> dict[int, float] | None:
    """Totals per tried option at the one place that shows a price for all of them.

    The highest varying amount is the full price; smaller ones are parts of it.
    """
    everywhere = [set(totals) for totals in trials.values()]
    places: set[str] = set[str]().union(*everywhere).intersection(*everywhere)
    varying = [p for p in places if len({totals[p] for totals in trials.values()}) > 1]
    if not varying:
        return None
    place = max(varying, key=lambda p: max(totals[p] for totals in trials.values()))
    return {option: totals[place] for option, totals in trials.items()}


class ProductConfigurator:
    """Applies the choices of one action to the current page."""

    def __init__(self, browser: object, refusal: Refusal) -> None:
        self._browser = browser
        self._refusal = refusal
        self._deadline = asyncio.get_running_loop().time() + _ACTION_SECONDS
        self._changed = 0
        self._notes: list[str] = []

    async def run(self, action: ProductOptionsAction) -> OptionsResult:
        before = page = await self._settled()
        error: str | None = None
        try:
            for choice in action.choices:
                page = await self._apply(page, choice)
        except ChoiceError as problem:
            error = str(problem)
            page = await self._settled()
        parts = [*self._notes, *([f"Stopped: {error}"] if error else [])]
        if action.choices:
            parts.append(_price_changes(before, page))
        record = "\n".join([*parts, configuration(page)])
        return OptionsResult(
            "\n".join([*parts, describe(page)]),
            record[:_MAX_RECORD_CHARS],
            self._changed,
            None if self._changed or error is None else f"{error}\n{describe(page)}",
        )

    async def _apply(self, page: OptionPage, choice: OptionChoice) -> OptionPage:
        number = _find_group(page, choice)
        group = page.groups[number]
        if choice.option.strip().casefold() == CHEAPEST:
            return await self._choose_cheapest(page, number)
        option = _find_option(group, choice.option)
        page = await self._choose(page, number, option)
        self._notes.append(f"“{group.title}”: chose “{group.options[option].name}” (checked).")
        return page

    async def _choose_cheapest(self, page: OptionPage, number: int) -> OptionPage:
        group = page.groups[number]
        available = [n for n, option in enumerate(group.options) if not option.disabled]
        if group.kind == "many" or not available:
            raise ChoiceError(
                f"“{group.title}” has no single cheapest option; choose by name, or leave "
                "optional extras off."
            )
        prices, source = option_prices(group), "printed prices"
        if prices is None:
            page, prices = await self._measure(page, number, available[:_MAX_TRIALS])
            source = "the page's price with each option"
        if prices is None:
            return await self._keep_standard(page, group, number, available)
        best = min(prices, key=lambda n: (prices[n], not group.options[n].chosen, n))
        page = await self._choose(page, _same_group(page, group, number), best)
        listed = "; ".join(f"{group.options[n].name[:60]} {prices[n]:,.2f}" for n in prices)
        unpriced = [group.options[n].name[:60] for n in available if n not in prices]
        note = f" No price is shown for {_quoted(unpriced)}." if unpriced else ""
        self._notes.append(
            f"“{group.title}”: chose the cheapest, “{group.options[best].name}” (checked), by "
            f"{source}: {listed}.{note}"
        )
        return page

    async def _keep_standard(
        self, page: OptionPage, group: OptionGroup, number: int, available: list[int]
    ) -> OptionPage:
        """No price differs between the options, so take the one already set, or the first."""
        chosen = [n for n in available if group.options[n].chosen]
        pick = (chosen or available)[0]
        page = await self._choose(page, _same_group(page, group, number), pick)
        self._notes.append(
            f"“{group.title}”: no price on the page changes between these options now, so the "
            f"standard one, “{group.options[pick].name}”, is chosen (checked). If prices "
            "appear after the other groups are chosen, ask for the cheapest here once more."
        )
        return page

    async def _measure(
        self, page: OptionPage, number: int, available: list[int]
    ) -> tuple[OptionPage, dict[int, float] | None]:
        """Try every option and read the page's own price for each."""
        group = page.groups[number]
        trials: dict[int, dict[str, float]] = {}
        for option in available:
            place = _same_group(page, group, number)
            page = await self._choose(page, place, option, quiet=_TRIAL_QUIET_SECONDS)
            trials[option] = _totals(page)
        return page, compare_trials(trials)

    async def _choose(
        self, page: OptionPage, number: int, option: int, quiet: float = _QUIET_SECONDS
    ) -> OptionPage:
        group, wanted = page.groups[number], page.groups[number].options[option]
        if wanted.chosen:
            return page
        if wanted.disabled:
            waiting = _undecided(page.groups[:number])
            hint = f" Choose first: {_quoted(waiting)}." if waiting else " It may be sold out."
            raise ChoiceError(f"“{wanted.name}” in “{group.title}” is not available.{hint}")
        if refusal := self._refusal(group, wanted):
            raise ChoiceError(refusal)
        for mouse in (False, True):
            if asyncio.get_running_loop().time() > self._deadline:
                raise ChoiceError("The time for one step is used; continue with the rest.")
            if await press_option(self._browser, number, option, wanted.name, mouse=mouse):
                self._changed += 1
                earlier = page
                page = await self._settled(lambda p: _is_chosen(p, group, wanted), quiet)
                if _is_chosen(page, group, wanted):
                    self._note_side_effects(earlier, page, group)
                    return page
                number = _same_group(page, group, number)
        raise ChoiceError(f"The page did not accept “{wanted.name}” in “{group.title}”.")

    def _note_side_effects(self, before: OptionPage, after: OptionPage, own: OptionGroup) -> None:
        """Stores can change another choice, for example when a colour is sold out."""
        was, now = _single_choices(before), _single_choices(after)
        for title, name in was.items():
            if title != own.title and title in now and now[title] != name:
                self._notes.append(
                    f"The page also changed “{title}” from “{name}” to “{now[title] or 'none'}”."
                )

    async def _settled(
        self, reached: Callable[[OptionPage], bool] | None = None, quiet: float = 0.0
    ) -> OptionPage:
        """Wait a bounded time until the options and prices have stopped changing."""
        clock = asyncio.get_running_loop().time
        deadline = clock() + _SETTLE_SECONDS
        last: OptionPage | None = None
        unchanged_since = clock()
        while True:
            try:
                current = await scan_options(self._browser)
            except Exception:
                # A choice can load another page during the read.
                current = None
            if current is None or current != last:
                unchanged_since = clock()
            calm = current == last and clock() - unchanged_since >= quiet
            if current is not None and calm and (reached is None or reached(current)):
                return current
            if clock() >= deadline:
                if current is None:
                    raise RuntimeError("The options of this page could not be read.")
                return current
            last = current
            await asyncio.sleep(_POLL_SECONDS)


def _single_choices(page: OptionPage) -> dict[str, str]:
    """The choice in every visible group whose title is unique on the page."""
    groups = [g for g in page.groups if g.kind != "many" and (g.shown or _is_closed_section(g))]
    titles = [group.title for group in groups]
    return {
        group.title: next((_plain_name(o) for o in group.options if o.chosen), "")
        for group in groups
        if titles.count(group.title) == 1
    }


def _chosen_names(group: OptionGroup) -> list[str]:
    return [option.name for option in group.options if option.chosen]


def _plain_name(option: ScannedOption) -> str:
    """The option without its price, which changes with the other choices."""
    text = _AMOUNT.sub(" ", option.name) or option.name
    return _normal(text) or option.text


def _same_group(page: OptionPage, group: OptionGroup, number: int) -> int:
    """The group's position after the page may have added or removed others."""
    names = {_plain_name(option) for option in group.options}
    same = [
        position
        for position, other in enumerate(page.groups)
        if other.title == group.title and names & {_plain_name(option) for option in other.options}
    ]
    if not same:
        raise ChoiceError(f"“{group.title}” is no longer on the page.")
    return number if number in same else same[0]


def _is_chosen(page: OptionPage, group: OptionGroup, option: ScannedOption) -> bool:
    try:
        current = page.groups[_same_group(page, group, 0)]
    except ChoiceError:
        return False
    return any(o.chosen and _plain_name(o) == _plain_name(option) for o in current.options)


def _price_changes(before: OptionPage, after: OptionPage) -> str:
    known = {(price.text, price.context) for price in before.prices}
    new = [p for p in after.prices if (p.text, p.context) not in known]
    if not new:
        return "No price outside the options changed."
    texts = dict.fromkeys(_NOTE_MARK.sub("", price.context) for price in new)
    shown = "; ".join(f"“{text}”" for text in list(texts)[:_MAX_PRICES_SHOWN])
    return f"Prices that changed with these choices: {shown}"


def configuration(page: OptionPage) -> str:
    """One line with every choice on the page now and the prices beside the options."""
    chosen = "; ".join(
        f"{group.title[:60]} = {', '.join(_chosen_names(group))[:100]}"
        for group in page.groups
        if _chosen_names(group) and (group.shown or _is_closed_section(group))
    )
    return f"Configuration on {page.url}: {chosen or 'nothing chosen'}. {_outside_prices(page)}"


def _outside_prices(page: OptionPage) -> str:
    texts = list(dict.fromkeys(_NOTE_MARK.sub("", price.context) for price in page.prices))
    listed = "; ".join(f"“{text}”" for text in texts[:_MAX_PRICES_SHOWN])
    return f"Prices outside the options: {listed}" if listed else "No price outside the options."


def _option_line(option: ScannedOption) -> str:
    mark = "x" if option.chosen else "-" if option.disabled else " "
    text = _NOTE_MARK.sub("", option.text)
    prices = amounts(text)
    price = f" — price {prices[0][0]}{prices[0][1]:,.2f}" if prices else ""
    details = text[len(option.name) :].strip() if text.startswith(option.name) else text
    off = " (not available now)" if option.disabled and not option.chosen else ""
    return f"  [{mark}] {option.name[:120]}{price}{off} {details[:_OPTION_CHARS]}".rstrip()


def _group_lines(group: OptionGroup) -> list[str]:
    rule = {"many": "optional, any", "list": "one, from a list"}.get(group.kind, "one")
    undecided = group.kind != "many" and not _chosen_names(group)
    lines = [f"“{group.title}” ({rule}{'; NOTHING CHOSEN YET' if undecided else ''})"]
    lines += [_option_line(option) for option in group.options[:_MAX_OPTIONS_SHOWN]]
    if len(group.options) > _MAX_OPTIONS_SHOWN:
        lines.append(f"  … {len(group.options) - _MAX_OPTIONS_SHOWN} more")
    return lines


def describe(page: OptionPage) -> str:
    """The option groups as they are on the page now."""
    lines = [f"Options read by code on {page.url} ([x] is chosen):"]
    shown = [group for group in page.groups if group.shown]
    for group in shown[:_MAX_GROUPS_SHOWN]:
        lines += _group_lines(group)
    if not shown:
        lines.append("none: this page has no option controls that code can read.")
    titles = [group.title for group in page.groups]
    # Several closed groups with one title are widgets, such as a comparison table.
    closed = [g for g in page.groups if _is_closed_section(g) and titles.count(g.title) == 1]
    if closed:
        lines.append("In closed sections of the page (they can be chosen here too):")
        for group in closed[:_MAX_CLOSED_SHOWN]:
            lines += _group_lines(group)
    lines.append(_outside_prices(page))
    return "\n".join(lines)
