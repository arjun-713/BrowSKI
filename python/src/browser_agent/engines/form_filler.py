"""Answer a whole form in one action: read every question, set the answers, prove each one.

The model decides the answers once, for all questions. Code reaches the controls, reads every
answer back from the page and only presses the form's button when nothing is missing.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.agent_pointer import show_pointer
from browser_agent.engines.form_scan import FormPage, FormPageCalls, FormQuestion
from browser_agent.engines.owned_tabs import wait_until_shown

_MAX_ANSWERS = 100
_ACTION_SECONDS = 120.0
_SETTLE_SECONDS = 1.5
_MENU_SECONDS = 2.0
_POLL_SECONDS = 0.05
_NEXT_PAGE_SECONDS = 4.0
_MAX_OPTIONS_SHOWN = 60
_OPTION_CHARS = 200
_ANSWER_CHARS = 90

FILL_FORM_DESCRIPTION = (
    "Read or answer a whole form at once: surveys, quizzes, applications, sign-up details. "
    "Always use it for forms with more than two questions instead of clicking and typing "
    "them one by one. Without answers it lists every question on the page with its number and "
    "options, also those outside the view. Then give the answers to all questions in one call, "
    'for example {"answers": [{"number": 1, "answer": ["Blue"]}, {"number": 2, "answer": '
    '["A sentence."]}], "then": "Next"}. Copy options exactly. Where several may be picked, '
    "judge every option on its own. Each answer is checked on the page. then names the button "
    "to press once everything is answered: Next, or Submit when the user wants the form sent. "
    "Give it together with the answers, because it is only pressed when every answer is in place. "
    'If the user wants to know the score or result, also give "afterwards": "View score".'
)


class FormAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: int = Field(ge=1, le=500, description="The question's number in the list.")
    # Written before the answer, so a quick model works it out instead of guessing.
    working: str = Field(
        default="",
        max_length=400,
        description="Where an answer has to be worked out, or several may be picked: the "
        "working in a few words, judging each option. Otherwise empty.",
    )
    answer: list[str] = Field(
        max_length=40, description="Option texts, or one text to type. Empty ticks nothing."
    )


class FillFormAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: list[FormAnswer] = Field(default_factory=list[FormAnswer], max_length=_MAX_ANSWERS)
    then: str = Field(default="", max_length=120, description="Button to press afterwards.")
    afterwards: str = Field(
        default="",
        max_length=120,
        description="Only with then, and only where the user wants something that shows after "
        "sending, such as a score or a receipt: the button or link that usually opens it, for "
        "example View score. It is pressed if the next page has it.",
    )


@dataclass(frozen=True)
class FormResult:
    summary: str
    # The checked answers, kept after older steps are summarized.
    record: str = ""
    filled: int = 0
    # Set when everything is answered and the named button may be pressed.
    press: str | None = None
    error: str | None = None
    # What the model has now seen; later answers refer to these numbers.
    page: FormPage | None = None


@dataclass(frozen=True)
class GivenAnswer:
    """An answer that is in place: as the model wrote it, and as the page's options name it."""

    answer: list[str]
    wanted: tuple[str, ...]


class AnswerError(ValueError):
    """An answer that could not be given, explained for the agent."""


_NUMBER_WORDS = {
    word: number
    for number, word in enumerate(
        ("one two three four five six seven eight nine ten eleven twelve").split(), 1
    )
}
_COUNT = rf"(\d{{1,4}}|{'|'.join(_NUMBER_WORDS)})"
_WORD_LIMIT = re.compile(
    rf"\b(?:at most|no more than|not more than|maximum(?: of)?|max\.?|up to) {_COUNT} words\b"
    rf"|\b{_COUNT} words (?:or (?:fewer|less)|at most|max(?:imum)?)\b",
    re.IGNORECASE,
)


def word_limit(question: str) -> int | None:
    """The most words a question allows, where it says so. Models miscount; code does not."""
    if (found := _WORD_LIMIT.search(" ".join(question.split()))) is None:
        return None
    count = (found[1] or found[2]).casefold()
    return _NUMBER_WORDS.get(count) or int(count)


def _word_goal(most: int) -> str:
    # Aiming lower leaves room for the model's miscounting.
    return f"at most {most} words, so aim for {max(1, most * 2 // 3)}"


Refusal = Callable[[FormQuestion, str], str | None]
Progress = Callable[[str], Awaitable[None]]


def _normal(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").split())


def _same_text(shown: tuple[str, ...], wanted: tuple[str, ...]) -> bool:
    """Fields may tidy typed text ("+91 98…" to "+91-98…"), but not change its characters."""
    first, second = (
        "".join(c for c in "".join(text).casefold() if not c.isspace()) for text in (shown, wanted)
    )
    if first == second:
        return True
    letters = ["".join(c for c in text if c.isalnum()) for text in (first, second)]
    return bool(letters[0]) and letters[0] == letters[1]


def match_option(question: FormQuestion, wanted: str) -> str:
    """The option meant by an answer: the same text, or the only one that starts with it."""
    goal = _normal(wanted)
    texts = {option: _normal(option) for option in question.options}
    exact = [option for option, text in texts.items() if text == goal]
    close = [option for option, text in texts.items() if text.rstrip(".:") == goal.rstrip(".:")]
    starts = [option for option, text in texts.items() if len(goal) > 2 and text.startswith(goal)]
    found = exact or close or starts
    if len(found) == 1:
        return found[0]
    raise AnswerError(
        f"“{wanted[:80]}” is not one of its options: {' | '.join(question.options[:20])}"
    )


def _holds(question: FormQuestion, wanted: tuple[str, ...]) -> bool:
    if question.kind == "many":
        return set(question.value) == set(wanted)
    if question.kind in {"text", "long"}:
        return _same_text(question.value, wanted)
    return [*map(_normal, question.value)] == [*map(_normal, wanted)]


def _key(page: FormPage, position: int) -> dict[str, object]:
    question = page.questions[position]
    same = [
        n
        for n, other in enumerate(page.questions)
        if (other.title, other.kind) == (question.title, question.kind)
    ]
    return {"title": question.title, "kind": question.kind, "occurrence": same.index(position)}


def _still_there(action: FillFormAction, listed: FormPage | None, page: FormPage) -> bool:
    if listed is None or listed.url != page.url:
        return False
    now = {tuple(_key(page, position).values()) for position in range(len(page.questions))}
    return all(
        tuple(_key(listed, answer.number - 1).values()) in now
        for answer in action.answers
        if answer.number <= len(listed.questions)
    )


class FormFiller:
    def __init__(self, browser: Any, refusal: Refusal, progress: Progress) -> None:
        self._browser = browser
        self._refusal = refusal
        self._progress = progress
        self._deadline = asyncio.get_running_loop().time() + _ACTION_SECONDS

    async def begin(self) -> FormPage:
        self._calls = await FormPageCalls.open(self._browser)
        return await self._calls.scan()

    async def give(self, listed: FormPage, answer: FormAnswer) -> GivenAnswer:
        """Set one answer and see it on the page."""
        if answer.number > len(listed.questions):
            raise AnswerError("there is no question with this number.")
        question = listed.questions[answer.number - 1]
        wanted = self._wanted(question, answer.answer)
        await self._give(_key(listed, answer.number - 1), question, wanted)
        await self._progress(f"Answered {answer.number}: {_shown(wanted)}")
        return GivenAnswer(answer.answer, wanted)

    async def run(
        self,
        action: FillFormAction,
        listed: FormPage | None,
        given: Mapping[int, GivenAnswer] | None = None,
    ) -> FormResult:
        """``given`` holds answers already in place; they are only read back at the end."""
        page = await self.begin()
        if not page.questions:
            return FormResult("", error="No form fields that code can read are on this page.")
        if not action.answers and not action.then:
            return FormResult(describe(page), page=page)
        if action.answers and not _still_there(action, listed, page):
            # Numbers only mean something for the questions the model has seen.
            text = f"Nothing filled yet; the numbers come from this list.\n{describe(page)}"
            return FormResult(text, page=page)
        problems: list[str] = []
        filled = 0
        asked: dict[int, tuple[str, ...]] = {}
        for answer in action.answers:
            assert listed is not None
            done = (given or {}).get(answer.number)
            if done is None or done.answer != answer.answer:
                if asyncio.get_running_loop().time() > self._deadline:
                    problems.append(f"{answer.number} and later: no time left now; call again.")
                    break
                try:
                    done = await self.give(listed, answer)
                except AnswerError as error:
                    problems.append(f"{answer.number}: {error}")
                    continue
            asked[answer.number - 1] = done.wanted
            filled += 1
        return await self._conclude(action, listed, asked, problems, filled)

    def _wanted(self, question: FormQuestion, answer: list[str]) -> tuple[str, ...]:
        if question.kind == "hand":
            raise AnswerError("use the ordinary actions for this field.")
        if question.kind in {"text", "long", "set"}:
            text = "\n".join(answer)
            if question.kind == "text":
                text = " ".join(text.split())
            if question.limit and len(text) > question.limit:
                raise AnswerError(f"at most {question.limit} characters fit.")
            words = sum(any(c.isalnum() for c in word) for word in text.split())
            if (most := word_limit(question.title)) is not None and words > most:
                raise AnswerError(f"“{text[:80]}” has {words} words; {_word_goal(most)}.")
            return (text,) if text else ()
        if question.kind == "menu" and not question.options:
            chosen = tuple(answer)
        else:
            chosen = tuple(dict.fromkeys(match_option(question, option) for option in answer))
        if question.kind != "many" and len(chosen) != 1:
            raise AnswerError("give exactly one of its options.")
        for option in chosen:
            if refusal := self._refusal(question, option):
                raise AnswerError(refusal)
        return chosen

    async def _give(
        self, key: dict[str, object], question: FormQuestion, wanted: tuple[str, ...]
    ) -> None:
        now = await self._now(key)
        if _holds(now, wanted):
            return
        if question.kind == "many":
            for option in question.options:
                if (option in wanted) != (option in now.value):
                    await self._tick(key, option, option in wanted)
            return
        if question.kind == "one":
            await self._pick(key, wanted[0], lambda q: q.value == wanted)
        elif question.kind == "menu":
            await self._pick_from_menu(key, wanted[0])
        elif question.kind in {"select", "set"}:
            await self._point(key)
            await self._act(key, act="set", value=wanted[0] if wanted else "")
            await self._reached(key, lambda q: _holds(q, wanted))
        else:
            await self._write(key, wanted[0] if wanted else "")

    async def _tick(self, key: dict[str, object], option: str, on: bool) -> None:
        await self._pick(key, option, lambda question: (option in question.value) == on)

    async def _pick(
        self, key: dict[str, object], option: str, reached: Callable[[FormQuestion], bool]
    ) -> None:
        """A real click; the control's own click only where the first one had no effect."""
        point = await self._point(key, option=option)
        if point is not None:
            await self._calls.click(point["x"], point["y"])
            if await self._becomes(key, reached):
                return
        await self._act(key, option=option, act="press")
        await self._reached(key, reached)

    async def _pick_from_menu(self, key: dict[str, object], option: str) -> None:
        def reached(question: FormQuestion) -> bool:
            return [_normal(value) for value in question.value] == [_normal(option)]

        for _ in range(2):
            reply = await self._calls.ask({**key, "option": option, "act": "place"})
            if reply["acted"] == "closed":
                point = await self._point(key)
                if point is None:
                    raise AnswerError("something covers this list.")
                await self._calls.click(point["x"], point["y"])
                if not await self._opened(key, option):
                    reply = await self._calls.ask({**key, "option": option, "act": "place"})
                    await self._calls.key("Escape", 27)
                    offered = " | ".join(reply.get("open", [])[:40])
                    raise AnswerError(f"“{option}” is not in its list: {offered or 'none shown'}")
            point = await self._point(key, option=option)
            if point is not None:
                await self._calls.click(point["x"], point["y"])
                if await self._becomes(key, reached):
                    return
        raise AnswerError(f"the page did not accept “{option}”.")

    async def _opened(self, key: dict[str, object], option: str) -> bool:
        """Wait until the option is shown and no longer moves with the opening animation."""
        clock = asyncio.get_running_loop().time
        end = clock() + _MENU_SECONDS
        last: object = None
        while clock() < end:
            reply = await self._calls.ask({**key, "option": option, "act": "place"})
            place: object = reply["acted"]
            if place != "closed":
                if place == last:
                    return True
                last = place
            await asyncio.sleep(_POLL_SECONDS)
        return last is not None

    async def _write(self, key: dict[str, object], text: str) -> None:
        point = await self._point(key)
        if point is not None:
            await self._calls.click(point["x"], point["y"])
        if await self._act(key, act="focus") != "done":
            raise AnswerError("this field does not take the keyboard.")
        if text:
            await self._calls.type(text)
        else:
            await self._calls.key("Backspace", 8)

        def reached(question: FormQuestion) -> bool:
            return _same_text(question.value, (text,))

        if not await self._becomes(key, reached):
            # Some fields format or refuse typed text; replace it once through the field itself.
            await self._act(key, act="set", value=text)
        await self._reached(key, reached)

    async def _point(
        self, key: dict[str, object], option: str | None = None
    ) -> dict[str, float] | None:
        """Bring a control into view, move the visible cursor there and say where to click."""
        command = {**key, "act": "place", **({"option": option} if option is not None else {})}
        reply = await self._calls.ask(command)
        if not isinstance(reply["acted"], dict):
            raise AnswerError("this question is no longer on the page.")
        place = cast(dict[str, dict[str, float]], reply["acted"])
        await show_pointer(self._browser, self._calls.session_id, box=place["box"], press=True)
        return place.get("point")

    async def _act(self, key: dict[str, object], **command: object) -> object:
        return (await self._calls.ask({**key, **command}))["acted"]

    async def _now(self, key: dict[str, object]) -> FormQuestion:
        reply = await self._calls.ask({**key, "act": "read"})
        if "question" not in reply:
            raise AnswerError("this question is no longer on the page.")
        return FormQuestion.model_validate(reply["question"])

    async def _becomes(
        self, key: dict[str, object], reached: Callable[[FormQuestion], bool]
    ) -> bool:
        clock = asyncio.get_running_loop().time
        end = clock() + _SETTLE_SECONDS
        while not reached(await self._now(key)):
            if clock() >= end:
                return False
            await asyncio.sleep(_POLL_SECONDS)
        return True

    async def _reached(
        self, key: dict[str, object], reached: Callable[[FormQuestion], bool]
    ) -> None:
        if not await self._becomes(key, reached):
            value = _shown((await self._now(key)).value)
            raise AnswerError(f"the page did not keep this answer; it shows {value}.")

    async def _conclude(
        self,
        action: FillFormAction,
        listed: FormPage | None,
        asked: dict[int, tuple[str, ...]],
        problems: list[str],
        filled: int,
    ) -> FormResult:
        """Read everything once more: later answers can change or add questions."""
        page = await self._calls.scan()
        confirmed: list[str] = []
        if listed is not None:
            places = {
                tuple(_key(page, position).values()): question
                for position, question in enumerate(page.questions)
            }
            for position, wanted in asked.items():
                now = places.get(tuple(_key(listed, position).values()))
                title = listed.questions[position].title
                if now is None or not _holds(now, wanted):
                    problems.append(f"{position + 1}: the answer was gone when checked again.")
                else:
                    confirmed.append(f"{title[:110]} = {_shown(wanted)}")
        empty = [
            f"{number}. {question.title[:80]}"
            for number, question in enumerate(page.questions, 1)
            if question.required and not question.value
        ]
        total = len(page.questions)
        parts = [f"{len(confirmed)} answers set and read back from the page ({total} questions)."]
        parts += [f"Not done, {problem}" for problem in problems]
        if empty:
            parts.append(f"Required and still empty: {'; '.join(empty[:20])}")
        press = None
        if action.then:
            press, refusal = _button(page, action.then, bool(problems or empty))
            parts += [refusal] if refusal else []
        elif page.buttons:
            parts.append(f"Buttons of the form: {' | '.join(page.buttons)}")
        if problems or empty:
            parts.append(describe(page))
        record = f"Form on {page.url}, answers read back by code: " + "; ".join(confirmed)
        return FormResult("\n".join(parts), record if confirmed else "", filled, press, page=page)


async def wait_for_next_page(browser: Any, before: FormPage) -> None:
    """After the form's button: give the page a moment to show what comes next."""
    clock = asyncio.get_running_loop().time
    end = clock() + _NEXT_PAGE_SECONDS
    titles = [question.title for question in before.questions]
    while clock() < end:
        await asyncio.sleep(0.2)
        try:
            page = await (await FormPageCalls.open(browser)).scan()
        except Exception:
            # The old page is going away while the next one loads.
            continue
        if page.url != before.url or [question.title for question in page.questions] != titles:
            await wait_until_shown(browser)
            return


def _button(page: FormPage, wanted: str, incomplete: bool) -> tuple[str | None, str]:
    if incomplete:
        return None, f"“{wanted}” was not pressed because the form is not complete."
    found = [name for name in page.buttons if _normal(name) == _normal(wanted)]
    if len(found) == 1:
        return found[0], ""
    return None, f"“{wanted}” is not a button of this form: {' | '.join(page.buttons) or 'none'}."


def _shown(answer: tuple[str, ...]) -> str:
    text = " + ".join(" ".join(part.split()) for part in answer) or "nothing"
    return f"“{text if len(text) <= _ANSWER_CHARS else text[: _ANSWER_CHARS - 1].rstrip() + '…'}”"


_HOW = {
    "one": "pick one",
    "many": "pick every one that fits",
    "select": "pick one from a list",
    "menu": "pick one from a list",
    "text": "type, one line",
    "long": "type, may be several lines",
    "hand": "needs the ordinary actions",
}
_NOTATION = {
    "date": "YYYY-MM-DD",
    "time": "HH:MM",
    "month": "YYYY-MM",
    "week": "YYYY-Www",
    "datetime-local": "YYYY-MM-DDTHH:MM",
    "number": "a number",
}


def describe(page: FormPage) -> str:
    """Every question with its number, for the model."""
    answered = sum(1 for question in page.questions if question.value)
    lines = [
        f"Form read by code on {page.url}: {len(page.questions)} questions, {answered} answered."
    ]
    for number, question in enumerate(page.questions, 1):
        how = _HOW.get(question.kind, "give")
        notes = [how, *([_NOTATION[question.format]] if question.format in _NOTATION else [])]
        notes += [f"at most {question.limit} characters"] if question.limit else []
        most = word_limit(question.title) if question.kind in {"text", "long"} else None
        notes += [_word_goal(most)] if most is not None else []
        notes += ["required"] if question.required else []
        # Many forms number their questions themselves.
        title = question.title.removeprefix(f"{number}. ").removeprefix(f"{number}) ")
        line = f"{number}. ({', '.join(notes)}) {title}"
        if question.options:
            shown = [option[:_OPTION_CHARS] for option in question.options[:_MAX_OPTIONS_SHOWN]]
            more = len(question.options) - len(shown)
            line += f"\n   options: {' | '.join(shown)}{f' | … {more} more' if more else ''}"
        elif question.kind == "menu":
            line += "\n   options: shown when it opens; give the exact text you expect"
        if question.value:
            line += f"\n   now: {_shown(question.value)}"
        lines.append(line)
    if page.buttons:
        lines.append(
            f"Buttons of the form: {' | '.join(page.buttons)}. To go on or to send it as the user "
            "asked, name one in then, together with the answers."
        )
    return "\n".join(lines)
