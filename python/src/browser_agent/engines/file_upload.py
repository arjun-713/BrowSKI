"""Put an attached file into a page's file field without any local file access.

The extension's debugger may not read local files, and the relay refuses it. The file's
bytes are handed to the page instead, which builds the same File object that choosing it
in the dialog would create.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.attachments import media_type

# A multiple of three, so that every piece decodes on its own.
_PIECE_BYTES = 3 * 256 * 1024
_CHOOSER_SECONDS = 4.0
_AFTER_UPLOAD_SECONDS = 1.5

UPLOAD_ATTACHMENT_DESCRIPTION = (
    "Upload a file the user attached to this task to the current page (resume, photo, "
    "invoice and so on). Give the attached file's name, and the index of the upload button "
    "or file field, or leave index out when the page has only one file field. Use this "
    "instead of clicking an upload button, which would open a file window on the user's "
    "screen. The user approves each file once per website. Check afterwards that the page "
    "shows the file, then submit the form if the task asks for it."
)

# Finds the file field for `this`: the element itself, its label's field, or the only file
# field in the closest surrounding section. Without an element it is the only one on the page.
_FIND_FIELD = """function() {
    const roots = [document];
    for (let i = 0; i < roots.length && roots.length < 400; i++)
        for (const element of roots[i].querySelectorAll('*'))
            if (element.shadowRoot) roots.push(element.shadowRoot);
    const fields = roots.flatMap(root => [...root.querySelectorAll('input[type=file]')])
        .filter(field => !field.disabled);
    if (this instanceof Element) {
        if (this.matches('input[type=file]')) return this;
        if (this.control?.type === 'file') return this.control;
        for (let node = this, level = 0; node && level < 8; level++) {
            const near = fields.filter(field => node.contains(field));
            if (near.length === 1) return near[0];
            // Pressing the button then shows which of them it belongs to.
            if (near.length > 1) return 'none';
            node = node.parentElement || node.getRootNode().host;
        }
    }
    return fields.length === 1 ? fields[0] : fields.length ? 'several' : 'none';
}"""

_DESCRIBE_FIELD = """function() {
    const text = [...(this.labels || [])].map(e => e.innerText).join(' ') ||
        this.getAttribute('aria-label') || this.closest('label,fieldset,section,form,div')
            ?.innerText || this.name || '';
    return JSON.stringify({label: text.replace(/\\s+/g, ' ').trim().slice(0, 80),
        accept: this.accept || '', multiple: this.multiple});
}"""

_SET_FILE = """function(pieces, name, type) {
    const bytes = pieces.map(piece => Uint8Array.from(atob(piece), c => c.charCodeAt(0)));
    const transfer = new DataTransfer();
    if (this.multiple)
        for (const file of this.files) if (file.name !== name) transfer.items.add(file);
    transfer.items.add(new File(bytes, name, {type, lastModified: Date.now()}));
    this.files = transfer.files;
    const held = [...this.files].map(file => [file.name, file.size]);
    this.dispatchEvent(new Event('input', {bubbles: true, composed: true}));
    this.dispatchEvent(new Event('change', {bubbles: true}));
    return JSON.stringify(held);
}"""


class UploadAttachmentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str = Field(min_length=1, max_length=200, description="Name of the attached file.")
    index: int | None = Field(
        default=None, ge=0, description="Index of the upload button or file field."
    )


class UploadError(RuntimeError):
    """An upload that did not happen, explained for the agent."""


class _FieldInfo(BaseModel):
    label: str
    accept: str
    multiple: bool


@dataclass(frozen=True)
class _Remote:
    """Calls into one page session; objects are released with the session's object group."""

    client: Any
    session_id: str

    async def call(self, object_id: str, function: str, *arguments: Any, by_value: bool) -> Any:
        result = await self.client.send.Runtime.callFunctionOn(
            params={
                "objectId": object_id,
                "functionDeclaration": function,
                "arguments": [
                    argument if isinstance(argument, dict) else {"value": argument}
                    for argument in arguments
                ],
                "returnByValue": by_value,
                "objectGroup": "browski-upload",
            },
            session_id=self.session_id,
        )
        if "exceptionDetails" in result:
            raise UploadError("The page did not accept the file.")
        return result["result"]

    async def evaluate(self, expression: str) -> str:
        result = await self.client.send.Runtime.evaluate(
            params={"expression": expression, "objectGroup": "browski-upload"},
            session_id=self.session_id,
        )
        return str(result["result"]["objectId"])

    async def node(self, backend_node_id: int) -> str:
        resolved = await self.client.send.DOM.resolveNode(
            params={"backendNodeId": backend_node_id, "objectGroup": "browski-upload"},
            session_id=self.session_id,
        )
        return str(resolved["object"]["objectId"])

    async def release(self) -> None:
        with suppress(Exception):
            await self.client.send.Runtime.releaseObjectGroup(
                params={"objectGroup": "browski-upload"}, session_id=self.session_id
            )


def accepts(accept: str, path: Path) -> bool:
    """Whether a field's ``accept`` list allows this file."""
    kinds = [kind.strip().casefold() for kind in accept.split(",") if kind.strip()]
    media = media_type(path)
    return not kinds or any(
        path.name.casefold().endswith(kind)
        if kind.startswith(".")
        else kind in {media, "*/*"} or (kind.endswith("/*") and media.startswith(kind[:-1]))
        for kind in kinds
    )


async def upload_file(
    browser: Any,
    path: Path,
    index: int | None,
    click: Callable[[], Awaitable[str | None]],
) -> str:
    """Give the file to the page's field; ``click`` presses the button at ``index``."""
    remote, element = await _session_for(browser, index)
    try:
        found = await remote.call(
            element or await remote.evaluate("window"), _FIND_FIELD, by_value=False
        )
        field = found.get("objectId")
        if found.get("value") == "several":
            raise UploadError(
                "The page has several file fields; give the index of the right upload button."
            )
        if field is None:
            if index is None:
                raise UploadError(
                    "No file field is on the page; give the index of its upload button."
                )
            field = await _field_from_chooser(browser, remote, click)
        described = await remote.call(field, _DESCRIBE_FIELD, by_value=True)
        info = _FieldInfo.model_validate_json(described["value"])
        if not accepts(info.accept, path):
            raise UploadError(f"This field only accepts {info.accept}, not “{path.name}”.")
        pieces = await remote.evaluate("[]")
        data = await asyncio.to_thread(path.read_bytes)
        for start in range(0, max(len(data), 1), _PIECE_BYTES):
            piece = base64.b64encode(data[start : start + _PIECE_BYTES]).decode("ascii")
            await remote.call(pieces, "function(piece) { this.push(piece); }", piece, by_value=True)
        held = await remote.call(
            field, _SET_FILE, {"objectId": pieces}, path.name, media_type(path), by_value=True
        )
        if [path.name, len(data)] not in json.loads(held["value"]):
            raise UploadError("The page's file field did not keep the file.")
    finally:
        await remote.release()
    # Many sites start uploading or show a preview right away.
    await asyncio.sleep(_AFTER_UPLOAD_SECONDS)
    where = f" “{info.label}”" if info.label else ""
    return (
        f"The page's file field{where} received “{path.name}” ({len(data):,} bytes). Check that "
        "the page shows it before you continue."
    )


async def _session_for(browser: Any, index: int | None) -> tuple[_Remote, str | None]:
    if index is None:
        page = await browser.get_current_page()
        if page is None:
            raise UploadError("The task has no open page.")
        return _Remote(browser.cdp_client, await page.session_id), None
    node = await browser.get_element_by_index(index)
    if node is None:
        raise UploadError("That element is no longer on the page; look at the page again.")
    # The node can live in a frame with its own session.
    session = await browser.cdp_client_for_node(node)
    remote = _Remote(session.cdp_client, session.session_id)
    return remote, await remote.node(node.backend_node_id)


async def _field_from_chooser(
    browser: Any, remote: _Remote, click: Callable[[], Awaitable[str | None]]
) -> str:
    """Press a button that creates its file field on demand, without showing the dialog."""
    opened: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    def on_chooser(event: Any, _session_id: str | None) -> None:
        if not opened.done() and "backendNodeId" in event:
            opened.set_result(int(event["backendNodeId"]))

    browser.cdp_client.register.Page.fileChooserOpened(on_chooser)
    intercept = remote.client.send.Page.setInterceptFileChooserDialog
    await intercept(params={"enabled": True}, session_id=remote.session_id)
    try:
        if error := await click():
            raise UploadError(error)
        async with asyncio.timeout(_CHOOSER_SECONDS):
            return await remote.node(await opened)
    except TimeoutError as error:
        raise UploadError(
            "That button did not ask for a file; choose the page's upload button."
        ) from error
    finally:
        with suppress(Exception):
            await intercept(params={"enabled": False}, session_id=remote.session_id)
