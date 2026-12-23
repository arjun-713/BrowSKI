"""Whole forms in one action: matching offline, every kind of control in a real Chrome page."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator, Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any, cast

import httpx
import pytest

from browser_agent.engines.contracts import EngineEvent, EngineStatus
from browser_agent.engines.evidence import EvidenceLog
from browser_agent.engines.form_ahead import AnswerReader
from browser_agent.engines.form_filler import AnswerError, describe, match_option, word_limit
from browser_agent.engines.form_scan import FormPage, FormQuestion
from browser_agent.engines.general import GeneralConfig, run_general
from browser_agent.engines.general_inference import InferenceMeter, MeteredTransport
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


def test_a_word_limit_is_read_from_the_question() -> None:
    assert word_limit("Say this in six words or fewer: “We are moving”") == 6
    assert word_limit("Describe yourself (max. 50 words)") == 50
    assert word_limit("Why us? At most\n120 words.") == 120
    # A target length or a minimum is not a limit.
    for free in (
        "Describe it in 50 words",
        "At least ten words",
        "Words you like",
        "Up to 6 people",
    ):
        assert word_limit(free) is None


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


def _reply(answers: list[dict[str, Any]], **more: str) -> str:
    # The model quoting an action in its own notes must not start anything.
    memory = 'Next: "action":[{"fill_form":{"answers":[{"number":9,"answer":["No"]}]}}]'
    action = {"fill_form": {"answers": answers, **more}}
    return json.dumps(
        {"evaluation_previous_goal": "", "memory": memory, "next_goal": "", "action": [action]}
    )


def test_answers_are_found_while_the_reply_is_still_written() -> None:
    answers = [
        {"number": 1, "working": "a } b", "answer": ['Say "hi" ]}']},
        {"number": 2, "working": "", "answer": ["Blue", "Red"]},
    ]
    text = _reply(answers, then="Next")
    reader = AnswerReader()
    found: list[tuple[int, int]] = []
    for position, character in enumerate(text):
        found += [(answer.number, position) for answer in reader.read(character)]
    assert [number for number, _ in found] == [1, 2]
    # Each one is there with its last character, not only once the reply is complete.
    first_end = text.index('"number": 2') - len(", {") - 1
    assert found[0][1] == first_end and found[1][1] < len(text) - len('"then": "Next"')
    assert AnswerReader().read(_reply([{"number": 0, "answer": ["x"]}])) == []
    assert AnswerReader().read('{"action": [{"click": {"index": 4}}]}') == []


def _events(*chunks: dict[str, Any]) -> bytes:
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
    return "".join([*lines, "data: [DONE]\n\n"]).encode()


def _piece(text: str | None, finish: str | None = None) -> dict[str, Any]:
    choice = {"index": 0, "delta": {"content": text}, "finish_reason": finish}
    return {"id": "x", "created": 1, "model": "fixture", "choices": [choice]}


async def test_an_overheard_reply_is_the_same_completion() -> None:
    heard: list[str] = []
    asked: list[dict[str, Any]] = []
    usage = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    replies = [
        _events(_piece("Hel"), _piece("lo"), _piece(None, "stop"), {"choices": [], "usage": usage}),
        _events(_piece("Hel")),
        _events({"error": {"message": "overloaded", "code": "server_error"}}),
    ]

    def model(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content))
        headers = {"content-type": "text/event-stream; charset=utf-8"}
        return httpx.Response(200, headers=headers, content=replies.pop(0))

    class Listener:
        def hear(self, text: str) -> None:
            heard.append(text)

    async def listen() -> Listener:
        return Listener()

    async def emit(_kind: str, **_values: Any) -> None:
        pass

    meter = InferenceMeter(10, emit)
    transport = MeteredTransport(httpx.MockTransport(model), meter, listen)
    async with httpx.AsyncClient(transport=transport) as client:

        async def ask() -> httpx.Response:
            return await client.post("https://api.openai.com/v1/x", json={"model": "fixture"})

        whole = (await ask()).json()
        assert heard == ["Hel", "lo"]
        assert whole["choices"][0]["message"]["content"] == "Hello"
        assert whole["choices"][0]["finish_reason"] == "stop" and whole["usage"] == usage
        assert (meter.input_tokens, meter.output_tokens, meter.failure) == (7, 3, None)
        assert asked[0]["model"] == "fixture" and asked[0]["stream"] is True
        # Half a reply is a failed call, never a shorter answer.
        with pytest.raises(httpx.RemoteProtocolError):
            await ask()
        assert meter.failure is not None and meter.failure.transient
        assert (await ask()).status_code == 500
        assert meter.failure.transient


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

        await page.evaluate(
            "() => { document.querySelector('label:has(#why)').firstChild.data ="
            " 'Why us, in three words or fewer?'; }"
        )
        assert "at most 3 words, so aim for 2" in (await fill()).extracted_content
        long = await fill(answers=numbered({"Why us, in three words or fewer?": ["We do like it"]}))
        assert "“We do like it” has 4 words; at most 3 words" in long.extracted_content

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


@_real_chrome
async def test_answers_go_in_while_the_model_still_writes_and_the_score_is_opened(
    pages: str,
) -> None:
    from browser_agent.engines.browser_use_runtime import ManagedBrowser

    answers = {**_ANSWERS, "Which plan?": ["Small"], "Best colour?": ["Green"]}
    events: list[EngineEvent] = []
    written = asyncio.Event()
    on_page_before_the_end: list[str] = []
    asked: list[str] = []

    def labels(kind: str) -> list[str]:
        return [event.label or "" for event in events if event.kind == kind]

    async def approve(request: ActionApproval) -> bool:
        asked.append(request.target)
        return True

    async def listen(event: EngineEvent) -> None:
        events.append(event)

    async with ManagedBrowser(highlight_elements=False) as owner:
        browser = cast(Any, owner.browser)
        await browser.start()
        page = await browser.get_current_page()
        await page.goto(f"{pages}/long_form.html")

        def numbered(body: dict[str, Any]) -> list[dict[str, Any]]:
            text = json.dumps(body["messages"], ensure_ascii=False)
            # The list was read before this first decision.
            found = {t: int(n) for n, t in re.findall(r"(\d+)\. \([^)]*\) ([^\\]+)", text)}
            return [{"number": found[title], "answer": a} for title, a in answers.items()]

        async def write(reply: str) -> AsyncIterator[bytes]:
            half = reply.index('"number"', len(reply) * 2 // 3)
            yield _events(_piece(reply[:half])).replace(b"data: [DONE]\n\n", b"")
            async with asyncio.timeout(20):
                while len(on_page_before_the_end) < 3:
                    await asyncio.sleep(0.05)
                    on_page_before_the_end[:] = labels("action_finished")[1:]
            written.set()
            yield _events(_piece(reply[half:]), _piece(None, "stop"))

        step = 0

        def model(request: httpx.Request) -> httpx.Response:
            nonlocal step
            body = json.loads(request.content)
            step += 1
            if step == 1:
                more = {"then": "Send application", "afterwards": "View score"}
                headers = {"content-type": "text/event-stream"}
                content = write(_reply(numbered(body), **more))
                return httpx.Response(200, headers=headers, content=content)
            if step == 2:
                # Only the refused answer is left; then the form is sent.
                assert "“Green” is not one of its options" in json.dumps(
                    body["messages"], ensure_ascii=False
                )
                colour = [a for a in numbered(body) if a["answer"] == ["Green"]]
                text = _reply(
                    [{**colour[0], "answer": ["Blue"]}],
                    then="Send application",
                    afterwards="View score",
                )
            elif step == 3:
                assert "Score: 9 of 9" in json.dumps(body["messages"])
                action = {"done": {"text": "The score is 9 of 9.", "success": True}}
                text = json.dumps(
                    {
                        "evaluation_previous_goal": "",
                        "memory": "",
                        "next_goal": "",
                        "action": [action],
                    }
                )
            else:
                assert labels("answer_proposed") == ["Checking the answer"]
                text = json.dumps({"verdict": True, "failure_reason": ""})
            message = {"role": "assistant", "content": text}
            choices = [{"index": 0, "finish_reason": "stop", "message": message}]
            reply = {"id": "x", "object": "chat.completion", "created": 1, "model": "fixture"}
            return httpx.Response(200, json={**reply, "choices": choices})

        result = await run_general(
            "Fill in this application form, send it and tell me the score",
            GeneralConfig(allow_paid_api=True, review_rounds=0, outage_delays=()),
            api_key="offline",
            cdp_url=browser.cdp_url,
            model_transport=httpx.MockTransport(model),
            event_sink=listen,
            approve_action=approve,
        )
    assert result.status is EngineStatus.COMPLETED and result.answer == "The score is 9 of 9."
    assert written.is_set() and on_page_before_the_end[0].startswith("Answered")
    started = labels("action_started")
    assert started[:2] == ["Reading the form's questions", "Filling in the form"]
    # Every answer was given once, also those that had a head start.
    given = [label.split(":")[0] for label in labels("action_finished") if "Answered" in label]
    assert len(given) == len(set(given)) == len(answers)
    assert asked == ["Send application"]
    assert [event.answer for event in events if event.answer] == ["The score is 9 of 9."]
