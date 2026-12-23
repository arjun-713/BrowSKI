"""Run fixed scripts on one page or element, for tools that exchange files with a page."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from typing import Any

_GROUP = "browski-files"


class PageFileError(RuntimeError):
    """A file that could not be exchanged with the page, explained for the agent."""


@dataclass(frozen=True)
class PageCalls:
    """Calls into one page session; objects are released with the session's object group."""

    client: Any
    session_id: str

    async def call(
        self,
        object_id: str,
        function: str,
        *arguments: Any,
        by_value: bool = True,
        user_gesture: bool = False,
    ) -> Any:
        result = await self.client.send.Runtime.callFunctionOn(
            params={
                "objectId": object_id,
                "functionDeclaration": function,
                "arguments": [
                    argument if isinstance(argument, dict) else {"value": argument}
                    for argument in arguments
                ],
                "returnByValue": by_value,
                "awaitPromise": True,
                "userGesture": user_gesture,
                "objectGroup": _GROUP,
            },
            session_id=self.session_id,
        )
        if "exceptionDetails" in result:
            raise PageFileError("The page did not accept that.")
        return result["result"]

    async def evaluate(self, expression: str) -> str:
        """The object behind an expression, for later calls."""
        result = await self.client.send.Runtime.evaluate(
            params={"expression": expression, "objectGroup": _GROUP},
            session_id=self.session_id,
        )
        return str(result["result"]["objectId"])

    async def node(self, backend_node_id: int) -> str:
        resolved = await self.client.send.DOM.resolveNode(
            params={"backendNodeId": backend_node_id, "objectGroup": _GROUP},
            session_id=self.session_id,
        )
        return str(resolved["object"]["objectId"])

    async def release(self) -> None:
        with suppress(Exception):
            await self.client.send.Runtime.releaseObjectGroup(
                params={"objectGroup": _GROUP}, session_id=self.session_id
            )


@dataclass(frozen=True)
class PageTarget:
    """The page, or one of its elements, that a file tool works on."""

    calls: PageCalls
    object_id: str
    backend_node_id: int | None = None


async def page_target(browser: Any, index: int | None) -> PageTarget:
    if index is None:
        page = await browser.get_current_page()
        if page is None:
            raise PageFileError("The task has no open page.")
        calls = PageCalls(browser.cdp_client, await page.session_id)
        return PageTarget(calls, await calls.evaluate("window"))
    node = await browser.get_element_by_index(index)
    if node is None:
        raise PageFileError("That element is no longer on the page; look at the page again.")
    # The node can live in a frame with its own session.
    session = await browser.cdp_client_for_node(node)
    calls = PageCalls(session.cdp_client, session.session_id)
    return PageTarget(calls, await calls.node(node.backend_node_id), node.backend_node_id)
