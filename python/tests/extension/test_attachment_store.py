"""Temporary files of the panel: complete, private, bounded and deleted."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from browser_agent.extension.attachment_store import (
    AttachmentStore,
    AttachmentTransferError,
    safe_name,
)


def _chunk(
    identity: str, data: bytes, *, size: int, index: int = 0, name: str = "cv.pdf"
) -> dict[str, object]:
    encoded = base64.b64encode(data).decode()
    return {"attachmentId": identity, "name": name, "size": size, "index": index, "data": encoded}


def test_joins_pieces_privately_and_deletes_them(tmp_path: Path) -> None:
    store = AttachmentStore(tmp_path / "files")
    store.add_chunk(_chunk("a", b"abc", size=5))
    store.add_chunk(_chunk("a", b"de", size=5, index=1))
    store.add_chunk(_chunk("b", b"other", size=5))
    first, second = store.files(["a", "b"])
    assert (first.name, first.read_bytes()) == ("cv.pdf", b"abcde")
    # Two different files may share a name; the agent must be able to tell them apart.
    assert (second.name, second.read_bytes()) == ("cv (2).pdf", b"other")
    assert first.stat().st_mode & 0o077 == 0 and first.parent.stat().st_mode & 0o077 == 0
    store.discard(["a"])
    assert not first.exists() and second.exists()
    store.clear()
    assert not (tmp_path / "files").exists()


def test_incomplete_or_faulty_transfers_never_reach_a_task(tmp_path: Path) -> None:
    store = AttachmentStore(tmp_path / "files")
    store.add_chunk(_chunk("short", b"abc", size=5))
    store.add_chunk(_chunk("gap", b"abc", size=6))
    store.add_chunk(_chunk("gap", b"abc", size=6, index=2))
    store.add_chunk(_chunk("long", b"abcdef", size=3))
    store.add_chunk({**_chunk("bad", b"abc", size=3), "data": "not base64!"})
    for identity in ("short", "gap", "long", "bad", "unknown"):
        with pytest.raises(AttachmentTransferError, match="Attach it again"):
            store.files([identity])


def test_names_cannot_leave_the_folder_and_storage_is_bounded(tmp_path: Path) -> None:
    assert safe_name("../../.ssh/config") == "_.._.ssh_config"
    assert safe_name("\0..") == "_.." and safe_name("...") == "file"
    assert safe_name("x" * 300 + ".pdf") == "x" * 116 + ".pdf"
    store = AttachmentStore(tmp_path / "files")
    for number in range(30):
        store.add_chunk(_chunk(f"id{number}", b"a", size=1, name="../../out.txt"))
    assert len(list((tmp_path / "files").iterdir())) == 10
    assert not (tmp_path / "out.txt").exists()
