"""Fill in a form's answers while the model is still writing the next ones.

Only a head start. The ``fill_form`` action itself still goes through every answer, gives the
ones that are missing or changed, reads the whole form back and alone presses its button.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

from pydantic import ValidationError

from browser_agent.engines.form_filler import AnswerError, FormAnswer, FormFiller, GivenAnswer
from browser_agent.engines.form_scan import FormPage

# Quotation marks inside the model's own sentences are escaped, so only a real action matches.
_ANSWERS = re.compile(r'"action"\s*:\s*\[\s*\{\s*"fill_form"\s*:\s*\{\s*"answers"\s*:\s*\[')


class AnswerReader:
    """Finds the finished answers in a reply that is still being written."""

    def __init__(self) -> None:
        self._text = ""
        self._position: int | None = None
        self._ended = False

    def read(self, piece: str) -> list[FormAnswer]:
        self._text += piece
        if self._position is None:
            start = _ANSWERS.search(self._text)
            if start is None:
                return []
            self._position = start.end()
        found: list[FormAnswer] = []
        while not self._ended:
            rest = self._text[self._position :].lstrip(" \t\r\n,")
            if not rest.startswith("{"):
                self._ended = bool(rest)
                break
            value: Any
            try:
                value, length = json.JSONDecoder().raw_decode(rest)
            except ValueError:
                break  # This answer is not finished yet.
            self._position = len(self._text) - len(rest) + length
            try:
                found.append(FormAnswer.model_validate(value))
            except ValidationError:
                self._ended = True
        return found


class AnswersAhead:
    """One reply's answers, given in order by a single background task."""

    def __init__(
        self,
        filler: Callable[[], FormFiller],
        listed: FormPage,
        started: Callable[[], Awaitable[None]],
    ) -> None:
        self._filler = filler
        self._listed = listed
        self._started = started
        self._reader = AnswerReader()
        self._waiting: asyncio.Queue[FormAnswer | None] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self.given: dict[int, GivenAnswer] = {}
        self.announced = False

    def hear(self, text: str) -> None:
        """The next piece of the model's reply."""
        for answer in self._reader.read(text):
            if self._task is None:
                self._task = asyncio.create_task(self._fill())
            self._waiting.put_nowait(answer)

    async def _fill(self) -> None:
        # Whatever goes wrong here is left to the action, which can explain it to the model.
        with suppress(Exception):
            filler = self._filler()
            page = await filler.begin()
            if page.url != self._listed.url:
                return
            self.announced = True
            await self._started()
            while (answer := await self._waiting.get()) is not None:
                with suppress(AnswerError):
                    self.given[answer.number] = await filler.give(self._listed, answer)

    async def finish(self) -> dict[int, GivenAnswer]:
        """Wait for the answers heard so far; what is in place now."""
        if self._task is not None:
            self._waiting.put_nowait(None)
            await self._task
        return self.given

    async def aclose(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
