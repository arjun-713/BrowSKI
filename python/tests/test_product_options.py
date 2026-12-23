"""Exact product configuration: price rules offline, choices in a real Chrome page."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, cast

import pytest

from browser_agent.engines.evidence import EvidenceLog
from browser_agent.engines.option_scan import OptionGroup, ScannedOption
from browser_agent.engines.product_options import (
    ProductConfigurator,
    ProductOptionsAction,
    amounts,
    compare_trials,
    option_prices,
)

_real_chrome = pytest.mark.skipif(
    os.environ.get("BROWSKI_ENGINE_E2E") != "1", reason="opt-in headless Chrome"
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("512GB From ₹30483.00/mo. with instant cashback or ₹189900.00", [("", 189900.0)]),
        ("₹ 141999.00 MRP: ₹ 169999.00 (Incl. of all taxes)Save ₹ 28000.00", [("", 141999.0)]),
        # The only price on a page may itself be labelled as the MRP.
        ("or MRP ₹263900.00 (inclusive of all taxes)", [("", 263900.0)]),
        ("24GB + $200", [("+", 200.0)]),
        ("16GB − ₹24,000.00", [("-", 24000.0)]),
        ("1.299,00 €", [("", 1299.0)]),
        ("Get ₹4000.00-₹92000.00 credit", []),
        ("$50 off", []),
        ("14-inch, 24GB", []),
    ],
)
def test_amounts_keep_outright_prices_only(text: str, expected: list[tuple[str, float]]) -> None:
    assert amounts(text) == expected


def _group(*options: tuple[str, str], disabled: frozenset[str] = frozenset()) -> OptionGroup:
    return OptionGroup(
        kind="one",
        title="Group",
        options=[
            ScannedOption(name=name, text=f"{name} {note}", disabled=name in disabled)
            for name, note in options
        ],
    )


def test_option_prices_compare_like_with_like() -> None:
    assert option_prices(_group(("16GB", "− $200"), ("24GB", ""), ("32GB", "+ $200"))) == {
        0: -200.0,
        1: 0.0,
        2: 200.0,
    }
    # A missing price beside full prices is unknown, not free.
    assert option_prices(_group(("256GB", "$900"), ("1TB", ""))) == {0: 900.0}
    assert option_prices(_group(("Plan", "$99"), ("No plan", ""))) == {0: 99.0, 1: 0.0}
    assert option_prices(_group(("Red", ""), ("Blue", ""))) is None
    sold_out = _group(("A", "$1"), ("B", "$2"), disabled=frozenset({"A"}))
    assert option_prices(sold_out) == {1: 2.0}


def test_trials_use_a_price_that_is_shown_for_every_option() -> None:
    trials = {
        0: {"total": 1200.0, "monthly part": 100.0, "only here": 5.0},
        1: {"total": 1100.0, "monthly part": 90.0},
    }
    assert compare_trials(trials) == {0: 1200.0, 1: 1100.0}
    assert compare_trials({0: {"total": 5.0}, 1: {"total": 5.0}}) is None
    assert compare_trials({0: {"a": 5.0}, 1: {"b": 6.0}}) is None


def test_whole_amounts_match_pages_that_print_decimals() -> None:
    log = EvidenceLog()
    log.record_page("https://shop.example/x", "Shop", "Total MRP ₹263900.00")
    log.record_configuration("Configuration on https://shop.example/x: Memory = 24GB.")
    report = log.report("The total is ₹2,63,900.")
    assert "263900 [answer" in report and "not found on any" not in report
    assert "Memory = 24GB" in report


@_real_chrome
async def test_configures_locked_closed_and_unpriced_groups(tmp_path: Path) -> None:
    from browser_agent.engines.browser_use_runtime import ManagedBrowser

    page_file = Path(__file__).parent / "helpers" / "configurator.html"
    async with ManagedBrowser(highlight_elements=False) as owner:
        browser = cast(Any, owner.browser)
        await browser.start()
        page = await browser.get_current_page()
        await page.goto(page_file.as_uri())

        async def run(*choices: tuple[str, str]) -> Any:
            action = ProductOptionsAction.model_validate(
                {"choices": [{"group": group, "option": option} for group, option in choices]}
            )
            return await ProductConfigurator(browser, lambda _, __: None).run(action)

        listed = await run()
        assert listed.changed == 0 and listed.error is None
        assert "“Size. Pick one.” (one; NOTHING CHOSEN YET)" in listed.summary
        assert "[-] Black (not available now)" in listed.summary
        assert "Compare the models" not in listed.summary

        locked = await run(("Colour", "Black"))
        assert "Choose first: “Size. Pick one.”" in locked.error
        early = await run(("Memory", "24GB"))
        assert "is not open yet" in early.error

        done = await run(
            ("Size", "cheapest"),
            ("Colour", "cheapest"),
            ("Memory", "24GB"),
            ("Protection", "cheapest"),
        )
        assert done.error is None, done.error
        assert "chose the cheapest, “14-inch” (checked), by printed prices" in done.summary
        # Black and Silver cost the same; Gold is 40 more and prints no price of its own.
        assert "Black 1,000.00; Silver 1,000.00; Gold 1,040.00" in done.summary
        assert "chose the cheapest, “No protection plan”" in done.summary
        assert "“Total ₹1,200.00”" in done.record
        assert "Memory = 24 GB" in done.record
        state = await page.evaluate(
            "() => JSON.stringify([document.title, "
            "...[...document.querySelectorAll('#shop input:checked')].map(e => e.id)])"
        )
        assert state == '["Configure Laptop","size0","colour0","memory1","plan0"]'

        unknown = await run(("Memory", "64GB"))
        assert "is not an option of “Memory”" in unknown.error and unknown.changed == 0


@_real_chrome
async def test_a_choice_that_needs_approval_is_left_to_a_normal_click(tmp_path: Path) -> None:
    from browser_agent.engines.browser_use_runtime import ManagedBrowser
    from browser_agent.engines.general_tools import InteractionPolicy, navigation_tools

    (tmp_path / "plans.html").write_text(
        "<h2>Purchase type</h2>"
        "<label><input type=radio name=t value=once checked>One time</label>"
        "<label><input type=radio name=t value=sub>Subscribe and save</label>"
    )
    async with ManagedBrowser(highlight_elements=False) as owner:
        browser = cast(Any, owner.browser)
        await browser.start()
        page = await browser.get_current_page()
        await page.goto((tmp_path / "plans.html").as_uri())
        policy = InteractionPolicy(goal="Choose", model_authored=True, evidence=EvidenceLog())
        tools = cast(Any, navigation_tools(policy))
        action = tools.registry.create_action_model().model_validate(
            {"product_options": {"choices": [{"group": "", "option": "Subscribe and save"}]}}
        )
        result = await tools.act(action, browser)
        assert "needs the user's approval" in str(result.error)
        assert await page.evaluate("() => document.querySelector('input').checked") == "True"
