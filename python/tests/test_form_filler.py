"""Whole forms in one action: matching offline, every kind of control in a real Chrome page."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any, cast

import pytest

from browser_agent.engines.evidence import EvidenceLog
from browser_agent.engines.form_filler import AnswerError, describe, match_option
from browser_agent.engines.form_scan import FormPage, FormQuestion
from browser_agent.engines.general_tools import InteractionPolicy, navigation_tools
from browser_agent.engines.lifecycle import ActionApproval

_real_chrome = pytest.mark.skipif(
    os.environ.get("BROWSKI_ENGINE_E2E") != "1", reason="opt-in headless Chrome"
)


def _question(*options: str) -> FormQuestion:
    return FormQuestion(kind="one", title="Plan?", options=options)


def test_an_answer_means_exactly_one_option() -> None:
    assert match_option(_question("Team", "Team plus"), "team") == "Team"
    assert match_option(_question("The sender’s address.", "Other"), "The sender's address") == (
        "The sender’s address."
    )
    assert match_option(_question("Yes, it follows", "No"), "Yes, it") == "Yes, it follows"
    for unclear in ("Team", "Large", ""):
        with pytest.raises(AnswerError, match="not one of its options"):
            match_option(_question("Team A", "Team B"), unclear)


def test_the_list_names_every_question_once_and_the_buttons() -> None:
    page = FormPage(
        url="https://forms.example/1",
        title="Form",
        questions=(
            FormQuestion(kind="many", title="1. Days?", options=("Mon", "Tue"), value=("Tue",)),
            FormQuestion(kind="set", title="Start", format="date", required=True),
            FormQuestion(kind="text", title="Code", limit=8),
        ),
        buttons=("Next", "Clear form"),
    )
    text = describe(page)
    assert "3 questions, 1 answered" in text
    assert "1. (pick every one that fits) Days?\n   options: Mon | Tue\n   now: “Tue”" in text
    assert "2. (give, YYYY-MM-DD, required) Start" in text
    assert "3. (type, one line, at most 8 characters) Code" in text
    assert "Next | Clear form" in text


_ANSWERS: dict[str, list[str]] = {
    "Which plan?": ["Team"],
    "Your name": ["Asha Rao"],
    "Best colour?": ["Blue"],
    "Which days suit you?": ["Monday", "Friday"],
    "Which city?": ["Delhi"],
    "Team size": ["10 to 99"],
    "Country": ["Netherlands"],
    "Start date": ["2027-01-15"],
    "People": ["12"],
    "Why us?": ["First line.\nSecond line."],
    "Nickname": ["asha"],
    "I accept the terms": ["I accept the terms"],
}


class _Pages(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def pages() -> Iterator[str]:
    folder = Path(__file__).parent / "helpers"
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Pages, directory=folder))
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@_real_chrome
async def test_fills_every_kind_of_field_and_sends_only_a_complete_form(pages: str) -> None:
    from browser_agent.engines.browser_use_runtime import ManagedBrowser

    asked: list[ActionApproval] = []

    async def approve(request: ActionApproval) -> bool:
        asked.append(request)
        return True

    policy = InteractionPolicy(
        goal="Apply", model_authored=True, approve=approve, evidence=EvidenceLog()
    )
    tools = cast(Any, navigation_tools(policy))
    async with ManagedBrowser(highlight_elements=False) as owner:
        browser = cast(Any, owner.browser)
        await browser.start()
        page = await browser.get_current_page()
        await page.goto(f"{pages}/long_form.html")

        async def fill(**params: Any) -> Any:
            model = tools.registry.create_action_model()
            return await tools.act(model.model_validate({"fill_form": params}), browser)

        def numbered(answers: dict[str, list[str]]) -> list[dict[str, Any]]:
            assert policy.form is not None
            titles = [q.title.split(". ")[-1] for q in policy.form.questions]
            return [{"number": titles.index(t) + 1, "answer": a} for t, a in answers.items()]

        # Numbers without a list mean nothing, so the list comes first.
        early = await fill(answers=[{"number": 1, "answer": ["Team"]}])
        assert "Nothing filled yet" in early.extracted_content
        listed = (await fill()).extracted_content
        assert "Search this site" not in listed and "Leave empty" not in listed
        assert "Switched off" not in listed and listed.count("needs the ordinary actions") == 2
        assert "now: “Tuesday”" in listed and "“Select…”" not in listed

        first = await fill(answers=numbered(_ANSWERS), then="Send application")
        text = first.extracted_content
        # The chosen plan added a required question, so nothing was sent.
        assert "12 answers set and read back" in text and "Not done" not in text
        assert "Required and still empty: " in text and "Team name" in text
        assert "was not pressed" in text and "Nickname = “asha”" in first.long_term_memory

        wrong = await fill(answers=numbered({"Best colour?": ["Green"], "Password": ["x"]}))
        assert "“Green” is not one of its options: Red | Blue" in wrong.extracted_content
        assert "use the ordinary actions" in wrong.extracted_content

        sent = await fill(answers=numbered({"Team name": ["Harbour"]}), then="send application")
        assert "Then pressed “Send application”" in sent.extracted_content
        values = json.loads(await page.evaluate("() => document.querySelector('#sent').innerText"))
    # "Send" is a button that asks the user first, also from here.
    assert [request.target for request in asked] == ["Send application"]
    assert values == {
        "plan": "b",
        "name": "Asha Rao",
        "colour": ["Blue"],
        "days": ["Monday", "Friday"],
        "city": "Delhi",
        "size": "10 to 99",
        "country": "nl",
        "start": "2027-01-15",
        "people": "12",
        "why": "First line.\nSecond line.",
        "nick": "ASHA",
        "terms": True,
        "trap": "",
        "team": "Harbour",
    }
