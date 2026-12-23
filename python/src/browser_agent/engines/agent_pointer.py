"""Asks the extension to move its visible cursor to the next target.

Decoration only: the cursor glides before the target is looked up, so a click never uses
coordinates that became old during the glide. Browsers without the extension relay do not
know this command, and no failure here may affect the action.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping
from typing import Any

SHOW_POINTER = "Browski.showPointer"
_LIMIT_SECONDS = 1.0


async def show_pointer(
    browser: Any,
    session_id: str,
    *,
    backend_node_id: int | None = None,
    box: Mapping[str, float] | None = None,
    press: bool = False,
) -> None:
    """Glide to an element or viewport box; ``press`` also shows a click there."""
    params: dict[str, object] = {"press": press}
    if backend_node_id is not None:
        params["backendNodeId"] = backend_node_id
    elif box is not None:
        params["box"] = dict(box)
    else:
        return
    with contextlib.suppress(Exception):
        async with asyncio.timeout(_LIMIT_SECONDS):
            await browser.cdp_client.send_raw(SHOW_POINTER, params, session_id=session_id)
