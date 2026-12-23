"""Shared steps for tests that drive the packaged side panel as a user would."""

from __future__ import annotations

from playwright.async_api import Locator, Page, expect


async def wait_until_connected(panel: Page) -> None:
    """The panel connects by itself when it opens."""
    await expect(panel.get_by_text("Ready", exact=True)).to_be_visible(timeout=20_000)


async def open_settings(panel: Page, *, advanced: bool = False) -> None:
    await panel.get_by_role("button", name="Settings", exact=True).click()
    if advanced:
        details = panel.locator("details.advanced-settings")
        if await details.get_attribute("open") is None:
            await details.locator("> summary").click()


async def close_settings(panel: Page) -> None:
    await panel.get_by_role("button", name="Back to task").click()


async def save_settings(panel: Page) -> None:
    save = panel.get_by_role("button", name="Save settings", exact=True)
    await save.click()
    await expect(save).to_be_disabled()


async def send_task(panel: Page, task: str) -> None:
    await panel.get_by_label("Task instruction").fill(task)
    await panel.get_by_role("button", name="Send task", exact=True).click()


async def expect_outcome(
    panel: Page, url: str, heading: str, *, starting_page: str | None = None
) -> None:
    """Fill the optional caller checks that decide completion."""
    await panel.locator(".task-outcome-fields > summary").click()
    if starting_page is not None:
        await panel.get_by_label("Starting page", exact=True).fill(starting_page)
    await panel.get_by_label("Expected final page URL").fill(url)
    await panel.get_by_label("Expected page heading").fill(heading)


def stamp(panel: Page, text: str) -> Locator:
    return panel.get_by_label("Task result").get_by_text(text, exact=True)
