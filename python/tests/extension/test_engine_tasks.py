"""Panel timeline: General shows one readable line per action; Fast keeps diagnostics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from browser_agent.engines.contracts import EngineEvent
from browser_agent.extension.engine_tasks import timeline_payload


def _payload(event: EngineEvent) -> dict[str, object] | None:
    return timeline_payload(event, session_id="s", run_id="r", sequence=1, request_id=None)


def _general(kind: str, **values: object) -> EngineEvent:
    return EngineEvent.model_validate(
        {"kind": kind, "engine": "general", "provider": "openai", **values}
    )


def test_general_actions_appear_once_with_their_public_goal() -> None:
    started = _payload(
        _general(
            "action_started",
            label="Clicked “Search”",
            detail="Search for the article",
            page_url="https://en.wikipedia.org/",
        )
    )
    assert started is not None
    assert started["label"] == "Clicked “Search”"
    assert started["detail"] == "Search for the article"
    assert started["pageUrl"] == "https://en.wikipedia.org/"
    assert _payload(_general("action_finished", label="Clicked “Search”", verified=None)) is None


def test_the_answer_is_shown_as_unchecked_while_the_judge_works() -> None:
    proposed = _payload(_general("answer_proposed", label="Checking the answer", answer="22/22"))
    assert proposed is not None
    assert (proposed["answer"], proposed["status"]) == ("22/22", "running")
    assert "verdict" not in proposed


def test_general_internal_diagnostics_stay_out_of_the_panel() -> None:
    for kind in ("inference_started", "inference_finished", "observation"):
        assert _payload(_general(kind)) is None


def test_general_failures_remain_visible() -> None:
    failed = _payload(_general("action_finished", label="Clicked “Buy”", verified=False))
    blocked = _payload(_general("approval_blocked", label="Action refused"))
    assert failed is not None and failed["label"] == "Clicked “Buy”"
    assert blocked is not None and blocked["status"] == "failed"


def test_fast_keeps_compact_provider_diagnostics() -> None:
    event = EngineEvent(kind="inference_finished", provider="laya", model="v19s", latency_ms=812)
    payload = _payload(event)
    assert payload is not None
    assert payload["detail"] == "fast / laya / v19s · 812 ms inference"


def test_terminal_timeline_detail_always_fits_the_extension_bound() -> None:
    # Regression: a long task summary in the final timeline line exceeded the
    # extension's 500-character detail bound, and the panel dropped the runtime.
    from browser_agent.extension.service import (
        _timeline_detail,  # pyright: ignore[reportPrivateUsage]
    )

    long_summary = "Price comparison incomplete. " * 60
    assert len(_timeline_detail({}, long_summary)) <= 500
    assert _timeline_detail({"reason": "The judge verified completion."}, long_summary) == (
        "The judge verified completion."
    )
    assert len(_timeline_detail({"reason": "x" * 900}, "")) <= 500


def test_reconnect_snapshot_keeps_the_start_and_newest_events_within_chromes_limit() -> None:
    from browser_agent.extension.service import (
        _fitting_events,  # pyright: ignore[reportPrivateUsage]
    )

    events: list[dict[str, object]] = [
        {"sequence": number, "detail": "é" * 500, "pageUrl": "https://x.test/" + "a" * 1900}
        for number in range(1, 401)
    ]
    fitting = _fitting_events(events)
    assert len(json.dumps(fitting).encode()) < 900_000
    assert fitting[0]["sequence"] == 1 and fitting[-1]["sequence"] == 400
    assert _fitting_events(events[:3]) == events[:3] and _fitting_events([]) == []


async def test_panel_approval_names_the_action_and_carries_the_real_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    from browser_agent.engines.lifecycle import ActionApproval, TaskControl
    from browser_agent.extension import service as service_module

    frames: list[dict[str, Any]] = []

    async def capture(_: object, frame: dict[str, Any]) -> None:
        frames.append(frame)

    async def ignore(_: object) -> None:
        pass

    monkeypatch.setattr(service_module, "_write_native_frame", capture)
    service: Any = service_module.ExtensionBridgeService(tmp_path / "bridge.sock")
    service._runtime_session = {"sessionId": "session", "status": "running"}
    service._run_id = "run"
    service._engine_control = TaskControl(
        "general", "openai", ignore, approvals=ignore, approval_wait_seconds=1800
    )
    request = ActionApproval("click", " Submit  order", "Placing an order or payment")
    await service._send_managed_approval(object(), request)
    approval = next(f for f in frames if f["type"] == "runtime.approval.required")["payload"][
        "approval"
    ]
    assert approval["details"] == {
        "action": "Click “Submit order”",
        "reason": "Placing an order or payment",
    }
    left = datetime.fromisoformat(approval["expiresAt"]) - datetime.now(UTC)
    assert 1790 < left.total_seconds() <= 1800
