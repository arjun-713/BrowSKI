"""Files taken from real pages: links, buttons, open documents, and what is refused."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any, cast

import pytest

pytest.importorskip("browser_use")

from browser_agent.engines.attachments import AttachmentError, Attachments
from browser_agent.engines.evidence import EvidenceLog
from browser_agent.engines.general_tools import InteractionPolicy, navigation_tools
from browser_agent.engines.lifecycle import ActionApproval

_real_chrome = pytest.mark.skipif(
    os.environ.get("BROWSKI_ENGINE_E2E") != "1", reason="opt-in headless Chrome"
)

_PDF = b"%PDF-1.4\n" + bytes(range(256)) * 9_000  # Longer than one piece, every byte value.
_PAGE = """<title>Order</title><h1>Order</h1>
<a id=named href="/files/17">Download invoice</a>
<a id=plain href="/files/terms.csv">Terms</a>
<a id=page href="/login">Get your ticket</a>
<a id=foreign href="http://localhost:%d/files/17">From another site</a>
<a id=program href="/files/setup.exe">Installer</a>
<a id=huge href="/files/huge.zip">Archive</a>
<a id=gone href="/files/gone.pdf">Old invoice</a>
<button id=made>Export report</button><button id=idle>Help</button>
<script>
  document.querySelector('#made').onclick = () => {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob(['a,b\\n1,2\\n'], {type: 'text/csv'}));
    link.download = 'report.csv';
    link.click();
  };
</script>"""


class _Site(BaseHTTPRequestHandler):
    requests: list[str] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        self.requests.append(self.path)
        headers = {"Content-Type": "text/html"}
        port = cast(ThreadingHTTPServer, self.server).server_port
        status, body = 200, (_PAGE % port).encode()
        match self.path:
            case "/files/17":
                body = _PDF
                headers = {
                    "Content-Type": "application/pdf",
                    "Content-Disposition": "attachment; filename*=UTF-8''Invoice%20N%C2%B017.pdf",
                }
            case "/files/terms.csv":
                body, headers = b"name,days\nreturn,14\n", {"Content-Type": "text/csv"}
            case "/files/setup.exe":
                body, headers = b"MZ", {"Content-Type": "application/octet-stream"}
            case "/files/huge.zip":
                body, headers = bytes(10 * 1024 * 1024 + 1), {"Content-Type": "application/zip"}
            case "/files/gone.pdf":
                status, body = 404, b"gone"
            case "/login":
                body = b"<h1>Please sign in</h1>"
            case _:
                pass
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except ConnectionError:
            return  # The page stops reading a file that is too large.


@_real_chrome
async def test_downloads_the_exact_bytes_and_explains_refusals(tmp_path: Path) -> None:
    from browser_agent.engines.browser_use_runtime import ManagedBrowser

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    Thread(target=server.serve_forever, daemon=True).start()
    files = Attachments((), EvidenceLog().record_page)
    files.folder = tmp_path / "files"
    policy = InteractionPolicy(goal="Collect", model_authored=True, attachments=files)
    tools = cast(Any, navigation_tools(policy))
    try:
        async with ManagedBrowser(highlight_elements=False) as owner:
            browser = cast(Any, owner.browser)
            await browser.start()
            page = await browser.get_current_page()
            await page.goto(f"http://127.0.0.1:{server.server_port}/")

            async def download(element: str | None) -> Any:
                state = await browser.get_browser_state_summary(
                    include_screenshot=False, cached=False
                )
                index = next(
                    (
                        i
                        for i, node in state.dom_state.selector_map.items()
                        if node.attributes.get("id") == element
                    ),
                    None,
                )
                params = {"index": index} if index is not None else {}
                action = tools.registry.create_action_model().model_validate(
                    {"download_file": params}
                )
                return await tools.act(action, browser)

            assert "upload_attachment" not in tools.registry.registry.actions
            saved = await download("named")
            assert saved.error is None, saved.error
            assert "“Invoice N°17.pdf”" in saved.extracted_content
            assert "Downloads folder" in saved.extracted_content
            assert files.files["Invoice N°17.pdf"].read_bytes() == _PDF
            assert _Site.requests.count("/files/17") == 1, "the site is asked once"
            assert {"read_attachment", "upload_attachment"} <= set(tools.registry.registry.actions)

            await download("named")
            assert len(files.files) == 1, "the same file again is not a second file"
            assert (await download("plain")).error is None
            made = await download("made")
            assert made.error is None, made.error
            assert files.files["report.csv"].read_text() == "a,b\n1,2\n"

            for element, reason in {
                "page": "leads to a web page",
                "foreign": "on another site",
                "program": "not a document",
                "huge": "larger than 10.0 MB",
                "gone": "error 404",
                "idle": "did not start a download",
                None: "shows a web page",
            }.items():
                refused = await download(element)
                assert reason in (refused.error or ""), (element, refused)
            assert sorted(files.files) == ["Invoice N°17.pdf", "report.csv", "terms.csv"]
            tab_url = json.loads(await page.evaluate("() => JSON.stringify(location.pathname)"))
            assert tab_url == "/", "nothing navigated"
    finally:
        server.shutdown()
        server.server_close()


def test_kept_files_get_their_own_safe_names(tmp_path: Path) -> None:
    files = Attachments((), EvidenceLog().record_page)
    with pytest.raises(AttachmentError, match="cannot be downloaded here"):
        files.keep("a.pdf", b"1")
    files.folder = tmp_path / "files"
    assert files.keep("../../a.pdf", b"1").parent == files.folder
    first = files.keep("b.pdf", b"1")
    assert files.keep("b.pdf", b"2").name == "b (2).pdf"
    assert files.keep("b.pdf", b"2").name == "b (2).pdf" and first.read_bytes() == b"1"


async def test_planning_asks_which_files_go_along(tmp_path: Path) -> None:
    from browser_agent.engines.later_checks import CheckRequest

    planned: list[CheckRequest] = []
    asked: list[ActionApproval] = []

    async def plan(request: CheckRequest) -> str:
        planned.append(request)
        return "1"

    async def approve(request: ActionApproval) -> bool:
        asked.append(request)
        return len(asked) > 1

    address = "about:blank"

    class Page:
        async def get_url(self) -> str:
            return address

    class Browser:
        agent_focus_target_id = "T"

        async def get_current_page(self) -> Page:
            return Page()

    files = Attachments((), EvidenceLog().record_page)
    files.folder = tmp_path
    files.keep("invoice.pdf", b"%PDF")
    policy = InteractionPolicy(
        goal="Later",
        model_authored=True,
        approve=approve,
        attachments=files,
        check_later=plan,
    )
    tools = cast(Any, navigation_tools(policy))
    wanted: dict[str, Any] = {"title": "Upload", "task": "Upload it", "minutes_from_now": 2}
    unclear = await tools.check_later(wanted, Browser())
    assert "“invoice.pdf”" in unclear.error and not asked
    upload = {**wanted, "files": ["invoice.pdf"], "upload_files": True}
    assert "Be on the web page" in (await tools.check_later(upload, Browser())).error
    assert not asked
    address = "https://shop.example/orders/17"
    assert "declined" in (await tools.check_later(upload, Browser())).error and not planned
    confirmed = await tools.check_later(upload, Browser())
    assert "with “invoice.pdf” (the user approved the upload" in confirmed.extracted_content
    assert asked[0].target == "invoice.pdf to shop.example" and " at " in asked[0].reason
    assert planned[0].upload_host == "shop.example"
    assert [path.name for path in planned[0].files] == ["invoice.pdf"]
    # The same wish in other words is neither stored nor asked about again.
    address += "#return"
    again = await tools.check_later({**upload, "title": "Return", "task": "Send it"}, Browser())
    assert "already planned" in again.error and len(planned) == 1 and len(asked) == 2
    await tools.check_later({**upload, "minutes_from_now": 20}, Browser())
    assert len(planned) == 2
