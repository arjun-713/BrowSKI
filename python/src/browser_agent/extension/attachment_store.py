"""Owner-only temporary storage for files the user attached in the side panel.

A file lives from its upload until the end of the task it belongs to. The whole folder is
emptied when the service starts and stops and when the extension disconnects.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from browser_agent.engines.attachments import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS

# Unsent leftovers are dropped oldest first, so the folder stays bounded.
_MAX_STORED = 2 * MAX_ATTACHMENTS
_MAX_NAME_CHARS = 120


class AttachmentTransferError(RuntimeError):
    """An attached file did not arrive completely; safe to show to the user."""


@dataclass
class _Upload:
    path: Path
    size: int
    received: int = 0
    pieces: int = 0
    broken: bool = False

    @property
    def complete(self) -> bool:
        return not self.broken and self.received == self.size


def safe_name(name: str) -> str:
    """A plain file name that keeps its extension and cannot leave its folder."""
    name = re.sub(r"[\x00-\x1f\x7f/\\:]+", "_", name).strip().lstrip(".") or "file"
    stem, dot, extension = name.rpartition(".")
    if not dot or len(extension) > 12:
        return name[:_MAX_NAME_CHARS]
    return f"{stem[: _MAX_NAME_CHARS - len(extension) - 1]}.{extension}"


class AttachmentStore:
    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._uploads: dict[str, _Upload] = {}

    def clear(self) -> None:
        self._uploads.clear()
        shutil.rmtree(self._directory, ignore_errors=True)

    def add_chunk(self, chunk: dict[str, object]) -> None:
        """Append one validated protocol chunk; a faulty transfer is reported at submit."""
        identity = cast(str, chunk["attachmentId"])
        upload = self._uploads.get(identity)
        if upload is None:
            upload = self._begin(identity, cast(str, chunk["name"]), cast(int, chunk["size"]))
        try:
            data = base64.b64decode(cast(str, chunk["data"]), validate=True)
        except (binascii.Error, ValueError):
            upload.broken = True
            return
        if chunk["index"] != upload.pieces or upload.received + len(data) > upload.size:
            upload.broken = True
        if upload.broken:
            return
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
        descriptor = os.open(upload.path, flags, 0o600)
        with os.fdopen(descriptor, "ab") as file:
            file.write(data)
        upload.pieces += 1
        upload.received += len(data)

    def _begin(self, identity: str, name: str, size: int) -> _Upload:
        while len(self._uploads) >= _MAX_STORED:
            self.discard([next(iter(self._uploads))])
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = self._directory / identity
        folder.mkdir(mode=0o700, exist_ok=True)
        broken = not 0 < size <= MAX_ATTACHMENT_BYTES
        self._uploads[identity] = _Upload(folder / safe_name(name), size, broken=broken)
        return self._uploads[identity]

    def files(self, identities: list[str]) -> tuple[Path, ...]:
        """The complete files of a task, each with a different name."""
        names: set[str] = set()
        paths: list[Path] = []
        for identity in identities:
            upload = self._uploads.get(identity)
            if upload is None or not upload.complete:
                name = f"“{upload.path.name}”" if upload else "An attached file"
                raise AttachmentTransferError(
                    f"{name} did not arrive completely. Attach it again and resend the task."
                )
            path, number = upload.path, 2
            while path.name.casefold() in names:
                path = upload.path.with_name(f"{upload.path.stem} ({number}){upload.path.suffix}")
                number += 1
            if path != upload.path:
                upload.path = upload.path.rename(path)
            names.add(path.name.casefold())
            paths.append(path)
        return tuple(paths)

    def discard(self, identities: list[str]) -> None:
        for identity in identities:
            if self._uploads.pop(identity, None) is not None:
                shutil.rmtree(self._directory / identity, ignore_errors=True)
