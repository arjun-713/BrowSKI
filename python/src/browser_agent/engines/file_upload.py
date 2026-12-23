"""Put a file into a page's file field or drop area without any local file access.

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
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.agent_pointer import show_pointer
from browser_agent.engines.attachments import media_type
from browser_agent.engines.page_calls import PageCalls, PageFileError, page_target

# A multiple of three, so that every piece decodes on its own.
_PIECE_BYTES = 3 * 256 * 1024
_CHOOSER_SECONDS = 4.0
_AFTER_UPLOAD_SECONDS = 1.5

UPLOAD_ATTACHMENT_DESCRIPTION = (
    "Upload one of this task's files (attached by the user, or downloaded with download_file) "
    "to the current page. Give the file's name, and the index of the upload button, file field "
    "or drop area, or leave index out when the page has only one. Use this "
    "instead of clicking an upload button, which would open a file window on the user's "
    "screen. The user approves every upload. Check afterwards that the page "
    "shows the file, then submit the form if the task asks for it."
)

# Finds the file field for `this`: the element itself, its label's field, or the only file
# field in the closest surrounding section. Without an element it is the only one on the page.
_FIND_FIELD = """function() {
    const roots = [document];
    for (let i = 0; i < roots.length && roots.length < 400; i++)
        for (const element of roots[i].querySelectorAll('*'))
            if (element.shadowRoot) roots.push(element.shadowRoot);
    const all = roots.flatMap(root => [...root.querySelectorAll('input[type=file]')]);
    const fields = all.filter(field => !field.matches(':disabled'));
    if (this instanceof Element) {
        const own = this.matches('input[type=file]') ? this : this.control;
        if (own?.type === 'file') return own.matches(':disabled') ? 'off' : own;
        for (let node = this, level = 0; node && level < 8; level++) {
            const near = fields.filter(field => node.contains(field));
            if (near.length === 1) return near[0];
            // Pressing the button then shows which of them it belongs to.
            if (near.length > 1) return 'none';
            if (level < 3 && all.some(field => node.contains(field))) return 'off';
            node = node.parentElement || node.getRootNode().host;
        }
    }
    if (fields.length) return fields.length === 1 ? fields[0] : 'several';
    return all.length && !(this instanceof Element) ? 'off' : 'none';
}"""

_DESCRIBE_FIELD = """function() {
    const text = [...(this.labels || [])].map(e => e.innerText).join(' ') ||
        this.getAttribute('aria-label') || this.closest('label,fieldset,section,form,div')
            ?.innerText || this.name || '';
    return JSON.stringify({label: text.replace(/\\s+/g, ' ').trim().slice(0, 80),
        accept: this.accept || '', multiple: this.multiple,
        held: [...this.files].map(file => [file.name, file.size])});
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


# Drops the file on `this`, or on the area that asks for it. A page that accepts drops
# cancels "dragover"; without that the browser itself would refuse the drop as well. Pages
# that cancel it everywhere only block stray drops, so there the area must ask for files.
_DROP_FILE = """function(pieces, name, type) {
    const asks = element => element.checkVisibility() && [...element.childNodes].some(node =>
        node.nodeType === 3 && /\\bdr(ag|op)/i.test(node.data));
    const area = this instanceof Element ? this :
        [...document.querySelectorAll('body *')].find(asks);
    if (!area) return false;
    const bytes = pieces.map(piece => Uint8Array.from(atob(piece), c => c.charCodeAt(0)));
    const transfer = new DataTransfer();
    transfer.items.add(new File(bytes, name, {type, lastModified: Date.now()}));
    const accepted = (kind, on = area) => !on.dispatchEvent(new DragEvent(kind,
        {bubbles: true, cancelable: true, composed: true, dataTransfer: transfer}));
    const everywhere = accepted('dragover', document.body);
    accepted('dragleave', document.body);
    let near = area;
    for (let level = 0; everywhere && !/\\bdr(ag|op)/i.test(near.innerText); level++) {
        near = near.parentElement;
        if (level === 2 || !near || near === document.body) return false;
    }
    const entered = accepted('dragenter');
    if (!accepted('dragover') && !entered) {
        accepted('dragleave');
        return false;
    }
    accepted('drop');
    return true;
}"""

# The closest visible part around `this`, in the coordinates of the main page only.
_VISIBLE_BOX = """function() {
    if (window !== top || !(this instanceof Element)) return null;
    let shown = this;
    const large = e => e.checkVisibility({opacityProperty: true}) && e.offsetWidth > 24 &&
        e.offsetHeight > 16;
    while (shown && !large(shown)) shown = shown.parentElement || shown.getRootNode().host;
    if (!shown || shown === document.body) return null;
    shown.scrollIntoView({block: 'center', behavior: 'instant'});
    const {x, y, width, height} = shown.getBoundingClientRect();
    return {x, y, width, height};
}"""


class UploadAttachmentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str = Field(min_length=1, max_length=200, description="Name of the file.")
    index: int | None = Field(
        default=None, ge=0, description="Index of the upload button or file field."
    )


class _FieldInfo(BaseModel):
    label: str
    accept: str
    multiple: bool
    held: list[tuple[str, int]]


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


async def _find_field(
    calls: PageCalls, object_id: str, path: Path
) -> tuple[str | None, _FieldInfo | None]:
    """The page's file field for this file, or nothing if the page shows none yet."""
    found = await calls.call(object_id, _FIND_FIELD, by_value=False)
    if found.get("value") == "off":
        raise PageFileError(
            "The page's file field is switched off, so the page takes no file yet. Do not try "
            "again before the page opens it; if that takes longer, plan the upload for then."
        )
    if found.get("value") == "several":
        raise PageFileError(
            "The page has several file fields; give the index of the right upload button."
        )
    field = found.get("objectId")
    if field is None:
        return None, None
    info = _FieldInfo.model_validate_json((await calls.call(field, _DESCRIBE_FIELD))["value"])
    if not accepts(info.accept, path):
        raise PageFileError(f"This field only accepts {info.accept}, not “{path.name}”.")
    return field, info


async def already_held(browser: Any, path: Path, index: int | None) -> str | None:
    """Look before the user is asked: a note if the field has the file, an error if it cannot."""
    target = await page_target(browser, index)
    try:
        _, info = await _find_field(target.calls, target.object_id, path)
    finally:
        await target.calls.release()
    size = (await asyncio.to_thread(path.stat)).st_size
    if info is None or (path.name, size) not in info.held:
        return None
    return (
        f"The page's file field already holds “{path.name}”; nothing was added. Do not add it "
        "again. Submit the form if the task asks for it, or wait until the page can take it."
    )


async def upload_file(
    browser: Any,
    path: Path,
    index: int | None,
    click: Callable[[], Awaitable[str | None]],
) -> str:
    """Give the file to the page's field or drop area; ``click`` presses ``index``."""
    target = await page_target(browser, index)
    calls = target.calls
    data = await asyncio.to_thread(path.read_bytes)
    try:
        field, info = await _find_field(calls, target.object_id, path)
        where = "drop area"
        if field is None:
            pieces = await _send(calls, data)
            await _point_at(browser, calls, target.object_id)
            dropped = await calls.call(
                target.object_id, _DROP_FILE, {"objectId": pieces}, path.name, media_type(path)
            )
            if not dropped["value"]:
                if index is None:
                    raise PageFileError(
                        "No file field is on the page; give the index of its upload button."
                    )
                chosen = await _field_from_chooser(browser, calls, click)
                field, info = await _find_field(calls, chosen, path)
        if field is not None and info is not None:
            await _point_at(browser, calls, field)
            pieces = await _send(calls, data)
            held = await calls.call(
                field, _SET_FILE, {"objectId": pieces}, path.name, media_type(path)
            )
            if [path.name, len(data)] not in json.loads(held["value"]):
                raise PageFileError("The page's file field did not keep the file.")
            where = f"file field “{info.label}”" if info.label else "file field"
    finally:
        await calls.release()
    # Many sites start uploading or show a preview right away.
    await asyncio.sleep(_AFTER_UPLOAD_SECONDS)
    return (
        f"The page's {where} received “{path.name}” ({len(data):,} bytes). Check that the page "
        "shows it before you continue."
    )


async def _send(calls: PageCalls, data: bytes) -> str:
    """Hand the bytes to the page in pieces; nothing on the page can reach them yet."""
    pieces = await calls.evaluate("[]")
    for start in range(0, max(len(data), 1), _PIECE_BYTES):
        piece = base64.b64encode(data[start : start + _PIECE_BYTES]).decode("ascii")
        await calls.call(pieces, "function(piece) { this.push(piece); }", piece)
    return pieces


async def _point_at(browser: Any, calls: PageCalls, object_id: str) -> None:
    """Show the visible cursor where the file goes; file fields themselves are often hidden."""
    with suppress(Exception):
        shown = await calls.call(object_id, _VISIBLE_BOX)
        if shown.get("value"):
            await show_pointer(browser, calls.session_id, box=shown["value"], press=True)


async def _field_from_chooser(
    browser: Any, calls: PageCalls, click: Callable[[], Awaitable[str | None]]
) -> str:
    """Press a button that creates its file field on demand, without showing the dialog."""
    opened: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    def on_chooser(event: Any, _session_id: str | None) -> None:
        if not opened.done() and "backendNodeId" in event:
            opened.set_result(int(event["backendNodeId"]))

    browser.cdp_client.register.Page.fileChooserOpened(on_chooser)
    intercept = calls.client.send.Page.setInterceptFileChooserDialog
    await intercept(params={"enabled": True}, session_id=calls.session_id)
    try:
        if error := await click():
            raise PageFileError(error)
        async with asyncio.timeout(_CHOOSER_SECONDS):
            return await calls.node(await opened)
    except TimeoutError as error:
        raise PageFileError(
            "That button did not ask for a file; choose the page's upload button."
        ) from error
    finally:
        with suppress(Exception):
            await intercept(params={"enabled": False}, session_id=calls.session_id)
