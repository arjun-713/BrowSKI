"""Take a file from a page: an invoice, a ticket, a report.

The page fetches the file itself, with its own sign-in, and hands over the bytes. No cookie,
download setting or local path crosses the relay. The same bytes then go to the user's
Downloads folder as a normal download of that page.
"""

from __future__ import annotations

import asyncio
import base64
import mimetypes
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from email.message import Message
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.agent_pointer import show_pointer
from browser_agent.engines.attachments import (
    MAX_ATTACHMENT_BYTES,
    SAVEABLE_TYPES,
    file_size,
)
from browser_agent.engines.page_calls import PageCalls, PageFileError, page_target

# A multiple of three, so that every piece decodes on its own.
_PIECE_BYTES = 3 * 256 * 1024
_FETCH_SECONDS = 60
_START_SECONDS = 6.0
_USER_COPY_SECONDS = 2.0

DOWNLOAD_FILE_DESCRIPTION = (
    "Download a file that the current page offers, such as an invoice, ticket, report or "
    "picture. Give the index of its download link or button, or leave index out when this tab "
    "itself shows the file. The file goes to the user's Downloads folder and stays available to "
    "you: read it with read_attachment, or give it to a website with upload_attachment. Use "
    "this instead of clicking a download link."
)

# Where the file of `this` is, or an empty address when only pressing it can tell.
_LOCATE = """function() {
    const page = location.href.split('#')[0];
    if (!(this instanceof Element)) {
        const web = /^(text\\/html|application\\/xhtml)/.test(document.contentType);
        return JSON.stringify({url: web ? '' : page, name: ''});
    }
    const link = this.closest('a[href]');
    if (link) {
        const own = link.href.split('#')[0] === page || /^javascript:/i.test(link.href);
        return JSON.stringify({url: own ? '' : link.href, name: link.download || ''});
    }
    const shown = this.matches('img,embed,iframe') ? this.currentSrc || this.src : '';
    return JSON.stringify({url: shown || '', name: ''});
}"""

_FETCH = """async function(url, limit) {
    let reply;
    try { reply = await fetch(url); } catch { return JSON.stringify({status: 0}); }
    const pieces = [];
    let size = 0;
    const reader = reply.ok && reply.body ? reply.body.getReader() : null;
    while (reader && size <= limit) {
        const {done, value} = await reader.read();
        if (done) break;
        size += value.length;
        pieces.push(value);
    }
    if (size > limit) void reader.cancel();
    else this.bytes = new Uint8Array(await new Blob(pieces).arrayBuffer());
    return JSON.stringify({status: reply.ok ? 200 : reply.status, size, url: reply.url || url,
        type: reply.headers.get('content-type') || '',
        disposition: reply.headers.get('content-disposition') || ''});
}"""

_READ_PIECE = """function(start, end) {
    const piece = this.bytes.subarray(start, end);
    let text = '';
    for (let at = 0; at < piece.length; at += 0x8000)
        text += String.fromCharCode(...piece.subarray(at, at + 0x8000));
    return btoa(text);
}"""

_GIVE_TO_USER = """function(name, type) {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([this.bytes], {type}));
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}"""


class DownloadFileAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    index: int | None = Field(
        default=None, ge=0, description="Index of the download link or button."
    )


class _Location(BaseModel):
    url: str
    name: str


class _Reply(BaseModel):
    status: int
    size: int = 0
    url: str = ""
    type: str = ""
    disposition: str = ""

    @property
    def media(self) -> str:
        return self.type.partition(";")[0].strip().casefold()


@dataclass(frozen=True)
class DownloadedFile:
    name: str
    data: bytes
    # Chrome started a normal download for the user.
    in_downloads: bool


class _Downloads:
    """Chrome's own notices about downloads that start on the page."""

    def __init__(self, client: Any) -> None:
        self._started: asyncio.Queue[_Location] = asyncio.Queue()
        client.register.Page.downloadWillBegin(self._on_start)

    def _on_start(self, event: Any, _session_id: str | None) -> None:
        self._started.put_nowait(
            _Location(url=str(event.get("url", "")), name=str(event.get("suggestedFilename", "")))
        )

    async def next(self, seconds: float) -> _Location | None:
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                return await self._started.get()
        return None


async def download_file(
    browser: Any, index: int | None, click: Callable[[], Awaitable[str | None]]
) -> DownloadedFile:
    """The file behind a link, a button (pressed with ``click``) or the open tab itself."""
    target = await page_target(browser, index)
    calls = target.calls
    downloads = _Downloads(calls.client)
    try:
        found = await calls.call(target.object_id, _LOCATE)
        place = _Location.model_validate_json(found["value"])
        started = None
        if not place.url:
            if index is None:
                raise PageFileError(
                    "This tab shows a web page, not a file; give the index of its download link."
                )
            started = place = await _press(downloads, click)
        elif target.backend_node_id is not None:
            await show_pointer(
                browser, calls.session_id, backend_node_id=target.backend_node_id, press=True
            )
        holder = await calls.evaluate("({})")
        async with asyncio.timeout(_FETCH_SECONDS):
            reply, data = await _fetch(calls, holder, place.url, already_saved=started is not None)
        name = file_name(place.name, reply)
        if started is None:
            with suppress(PageFileError):
                await calls.call(holder, _GIVE_TO_USER, name, reply.media, user_gesture=True)
                started = await downloads.next(_USER_COPY_SECONDS)
        return DownloadedFile(name, data, in_downloads=started is not None)
    finally:
        await calls.release()


async def _press(downloads: _Downloads, click: Callable[[], Awaitable[str | None]]) -> _Location:
    if error := await click():
        raise PageFileError(error)
    started = await downloads.next(_START_SECONDS)
    if started is None:
        raise PageFileError(
            "That did not start a download. If the file opened in a new tab, switch to that tab "
            "and use download_file there without an index."
        )
    return started


async def _fetch(
    calls: PageCalls, holder: str, url: str, *, already_saved: bool
) -> tuple[_Reply, bytes]:
    saved = " It is in the user's Downloads folder, but not available to you." * already_saved
    if urlsplit(url).scheme not in {"http", "https", "blob", "data"}:
        raise PageFileError(f"This kind of link holds no file.{saved}")
    fetched = await calls.call(holder, _FETCH, url, MAX_ATTACHMENT_BYTES)
    reply = _Reply.model_validate_json(fetched["value"])
    if reply.status == 0:
        raise PageFileError(
            f"This page cannot read that file, probably because it is on another site.{saved} "
            "Open its link in a new tab and use download_file there without an index."
        )
    if reply.status != 200:
        raise PageFileError(f"The site answered with error {reply.status}, not a file.{saved}")
    if reply.media in {"text/html", "application/xhtml+xml"}:
        raise PageFileError(
            "The link leads to a web page, not a file. Open it and look for the file there."
        )
    if reply.size > MAX_ATTACHMENT_BYTES:
        raise PageFileError(f"The file is larger than {file_size(MAX_ATTACHMENT_BYTES)}.{saved}")
    if reply.size == 0:
        raise PageFileError(f"The file is empty.{saved}")
    data = bytearray()
    while len(data) < reply.size:
        piece = await calls.call(holder, _READ_PIECE, len(data), len(data) + _PIECE_BYTES)
        data += base64.b64decode(piece["value"])
    return reply, bytes(data)


def file_name(wanted: str, reply: _Reply) -> str:
    """The name the page or server gives the file, with an extension that fits its type."""
    header = Message()
    header["Content-Disposition"] = reply.disposition
    path = urlsplit(reply.url).path if reply.url.startswith("http") else ""
    name = header.get_filename() or wanted or PurePosixPath(unquote(path)).name or "file"
    if PurePosixPath(name).suffix.casefold() not in SAVEABLE_TYPES:
        extension = mimetypes.guess_extension(reply.media) or ""
        if extension not in SAVEABLE_TYPES:
            raise PageFileError(f"“{name}” is not a document, picture, table or archive.")
        name += extension
    return name
