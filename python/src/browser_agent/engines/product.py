"""Shared product dispatch; explicit configuration selects one engine for a task."""

from __future__ import annotations

import os
from pathlib import Path

from browser_agent.cli.config import (
    BrowskiConfig,
    ExecutionEngine,
    FastProviderName,
    PrivacyMode,
    TextProviderName,
    TraceLevel,
)
from browser_agent.credentials import configured_openai_api_key
from browser_agent.engines.contracts import CompletionCriteria, EngineResult, EventSink
from browser_agent.engines.fast_contract import FastDecisionProvider
from browser_agent.engines.lifecycle import TaskControl
from browser_agent.engines.task_context import TaskContext


class EngineConfigurationError(ValueError):
    """Safe actionable configuration failure before browser execution."""


def preflight_general(config: BrowskiConfig) -> str:
    """Return the OpenAI key, or raise before any browser is touched."""
    options = config.agent
    if options.text_provider is not TextProviderName.OPENAI or not options.allow_paid_api:
        raise EngineConfigurationError(
            "General needs generative inference. Explicitly select OpenAI text and permit "
            "paid API calls, or choose local Fast/Laya."
        )
    if config.privacy.mode is not PrivacyMode.STANDARD:
        raise EngineConfigurationError(
            "Hosted General inference is unavailable in this privacy mode."
        )
    api_key = configured_openai_api_key()
    if not api_key:
        raise EngineConfigurationError("Add your OpenAI API key in Settings to run tasks.")
    return api_key


def _local_navigation_provider(config: BrowskiConfig) -> FastDecisionProvider | None:
    """Laya to choose between similar links in visit_pages; None when off or not installed.

    The model process starts on first use, so tasks that never follow links pay nothing.
    """
    from importlib.util import find_spec

    from browser_agent.engines.fast_providers import LayaFastProvider
    from browser_agent.engines.laya_worker import validate_checkpoint

    if not config.agent.general_local_navigation or find_spec("torch") is None:
        return None
    checkpoint = Path(config.agent.laya_checkpoint)
    try:
        validate_checkpoint(checkpoint)
    except ValueError:
        return None
    return LayaFastProvider(checkpoint)


async def _execute_selected_task(
    goal: str,
    config: BrowskiConfig,
    *,
    start_url: str | None,
    criteria: CompletionCriteria | None,
    events: EventSink,
    control: TaskControl,
    headless: bool = False,
    cdp_url: str | None = None,
    context: TaskContext | None = None,
) -> EngineResult:
    options = config.agent
    if options.engine is ExecutionEngine.GENERAL:
        from browser_agent.engines.general import GeneralConfig, run_general

        api_key = preflight_general(config)
        local_provider = _local_navigation_provider(config)
        task = goal if not start_url else f"{goal}\nStarting page supplied by user: {start_url}"
        return await run_general(
            task,
            GeneralConfig(
                model=options.text_model,
                allow_paid_api=True,
                headless=headless,
                max_steps=options.general_max_steps,
                max_calls=options.general_max_calls,
                timeout_seconds=options.general_timeout_seconds,
                max_failures=options.general_max_failures,
                step_timeout=options.general_step_timeout,
                search_engine=options.general_search_engine.value,
                reasoning_effort=options.general_reasoning_effort.value,
            ),
            api_key=api_key,
            cdp_url=cdp_url,
            criteria=criteria,
            event_sink=events,
            cancel=control.cancel,
            before_decision=control.decision_boundary,
            approve_action=control.approval_handler,
            local_provider=local_provider,
            context=context,
        )
    if options.engine is not ExecutionEngine.FAST:
        raise EngineConfigurationError("Managed dispatch supports General and Fast only.")
    if context is not None and context.attachments:
        raise EngineConfigurationError(
            "Fast cannot use attached files. Choose General in Settings, or remove them."
        )
    if start_url is None:
        raise EngineConfigurationError(
            "Choose a starting page or include its HTTP(S) URL in the task."
        )
    from browser_agent.engines.fast import FastConfig, run_fast
    from browser_agent.engines.fast_providers import JevFastProvider, LayaFastProvider

    provider: FastDecisionProvider
    if options.fast_provider is FastProviderName.LAYA:
        from browser_agent.engines.laya_worker import validate_checkpoint

        checkpoint = Path(options.laya_checkpoint)
        try:
            validate_checkpoint(checkpoint)
        except ValueError as error:
            raise EngineConfigurationError(str(error)) from error
        provider = LayaFastProvider(checkpoint)
    else:
        if config.privacy.mode is not PrivacyMode.STANDARD:
            raise EngineConfigurationError(
                "Hosted Jev inference is unavailable in this privacy mode; use Laya."
            )
        try:
            provider = JevFastProvider(
                api_key=os.environ.get("TYPESAFE_API_KEY"),
                allow_paid_api=options.allow_paid_api,
                endpoint=options.jev_endpoint,
            )
        except ValueError as error:
            raise EngineConfigurationError(str(error)) from error
    return await run_fast(
        goal,
        start_url,
        provider,
        FastConfig(
            headless=headless,
            detailed_trace=config.debug.enabled and config.traces.level is TraceLevel.DETAILED,
        ),
        criteria=criteria,
        event_sink=events,
        cancel=control.cancel,
        before_decision=control.decision_boundary,
        approve_action=control.approval_handler,
    )


async def execute_managed_task(
    goal: str,
    config: BrowskiConfig,
    *,
    start_url: str | None,
    criteria: CompletionCriteria | None,
    events: EventSink,
    control: TaskControl,
    headless: bool = False,
    cdp_url: str | None = None,
    run_id: str | None = None,
    session_id: str | None = None,
    context: TaskContext | None = None,
) -> EngineResult:
    """Bind bounded opt-in diagnostics around the shared CLI/extension dispatch."""
    import asyncio
    import uuid

    from browser_agent.engines.keep_awake import keep_awake
    from browser_agent.telemetry.debug_log import DebugRecorder, record_debug

    selected_run = run_id or str(uuid.uuid4())
    selected_session = session_id or str(uuid.uuid4())
    with keep_awake(), DebugRecorder(config.debug).bind(selected_run, selected_session):
        record_debug(
            "task.received",
            {
                "prompt": "[General task prompt omitted]"
                if config.agent.engine is ExecutionEngine.GENERAL
                else goal,
                "engine": config.agent.engine.value,
                "provider": config.agent.fast_provider.value
                if config.agent.engine is ExecutionEngine.FAST
                else config.agent.text_provider.value,
            },
        )
        try:
            result = await _execute_selected_task(
                goal,
                config,
                start_url=start_url,
                criteria=criteria,
                events=events,
                control=control,
                headless=headless,
                cdp_url=cdp_url,
                context=context,
            )
        except EngineConfigurationError as error:
            record_debug("task.blocked", {"category": "configuration", "message": str(error)})
            raise
        except asyncio.CancelledError:
            record_debug("task.cancelled", {"category": "cancellation"})
            raise
        except Exception as error:
            record_debug("task.error", {"category": "runtime", "error_type": type(error).__name__})
            raise
        result = result.model_copy(update={"run_id": selected_run})
        record_debug(
            "task.result",
            result.model_dump(mode="json", exclude={"answer", "evidence", "verdict_reason"}),
        )
        return result
