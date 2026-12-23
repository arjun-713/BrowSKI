"""Conservative approval boundary around official Browser Use interaction tools."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast
from urllib.parse import urlsplit

from pydantic import BaseModel

from browser_agent.engines.agent_pointer import show_pointer
from browser_agent.engines.attachments import (
    READ_ATTACHMENT_DESCRIPTION,
    AttachmentError,
    Attachments,
    ReadAttachmentAction,
)
from browser_agent.engines.browser_use_runtime import is_http_url, read_page_evidence
from browser_agent.engines.evidence import EvidenceLog
from browser_agent.engines.file_download import (
    DOWNLOAD_FILE_DESCRIPTION,
    DownloadFileAction,
    download_file,
)
from browser_agent.engines.file_upload import (
    UPLOAD_ATTACHMENT_DESCRIPTION,
    UploadAttachmentAction,
    already_held,
    upload_file,
)
from browser_agent.engines.form_ahead import AnswersAhead
from browser_agent.engines.form_filler import (
    FILL_FORM_DESCRIPTION,
    FillFormAction,
    FormFiller,
    wait_for_next_page,
)
from browser_agent.engines.form_scan import FormPage, FormPageCalls, FormQuestion
from browser_agent.engines.later_checks import (
    STOP_CHECKS_DESCRIPTION,
    CheckLater,
    CheckLaterAction,
    CheckLimitError,
    CheckRequest,
    CheckRun,
    CheckTimeError,
    StopChecksAction,
    check_later_description,
    describe_plan,
    due_time,
    is_same_plan,
)
from browser_agent.engines.lifecycle import ActionApproval, ApprovalHandler
from browser_agent.engines.local_path import (
    VISIT_PAGES_DESCRIPTION,
    LocalPathRunner,
    VisitPagesAction,
    read_page_text,
)
from browser_agent.engines.native_fields import (
    native_field_state,
    post_native_field_state,
    resolve_native_option,
    validate_native_date,
)
from browser_agent.engines.option_scan import OptionGroup, ScannedOption
from browser_agent.engines.owned_tabs import (
    OwnedTab,
    TabStateChanged,
    focus_owned_tab,
    wait_until_shown,
)
from browser_agent.engines.page_calls import PageFileError
from browser_agent.engines.page_table import (
    RECALL_PAGES_DESCRIPTION,
    TABULATE_PAGES_DESCRIPTION,
    RecallPagesAction,
    TabulatePagesAction,
)
from browser_agent.engines.page_values import RANK_VALUES_DESCRIPTION, RankValuesAction
from browser_agent.engines.product_options import (
    PRODUCT_OPTIONS_DESCRIPTION,
    ProductConfigurator,
    ProductOptionsAction,
)
from browser_agent.engines.risk import RISK_TARGET_SCRIPT, RiskTarget, classify_risk
from browser_agent.engines.source_transfer import SourceTransfer
from browser_agent.task_literals import TaskLiteralError, normalize_field_label

if TYPE_CHECKING:
    from browser_use import Tools


# Fixed browser-owned inspection, never model-authored JavaScript. The raw state
# stays in memory; only its hash survives the approval wait. Refuse huge pages
# instead of treating a truncated page as an unchanged page.
_APPROVAL_STATE = """() => {
    const doc = this.ownerDocument;
    if (doc.defaultView !== doc.defaultView.top) return null;
    const html = doc.documentElement.outerHTML;
    if (html.length > 1000000) return null;
    const rect = this.getBoundingClientRect();
    const state = JSON.stringify({
        url: doc.location.href, documentEpoch: doc.defaultView.performance.timeOrigin, html,
        values: Array.from(doc.querySelectorAll('input,textarea,select')).map(e =>
            [e.value, e.checked, e.selectedIndex]),
        target: [this.isConnected, this.matches(':disabled'), this.readOnly, this.tagName,
                 this.type, rect.x, rect.y, rect.width, rect.height]
    });
    return state.length <= 1000000 ? state : null;
}"""


# General approvals can stay open for minutes on live sites, where clocks, adverts and
# counters rewrite unrelated markup constantly. Bind to what the user is approving: the
# page, the exact control, every form value and the text of the control's own section.
_SECTION_APPROVAL_STATE = """() => {
    const doc = this.ownerDocument;
    if (doc.defaultView !== doc.defaultView.top) return null;
    const rect = this.getBoundingClientRect();
    const section = this.closest('form,dialog,[role=dialog],article,section,main') || doc.body;
    const state = JSON.stringify({
        url: doc.location.href, documentEpoch: doc.defaultView.performance.timeOrigin,
        section: section.innerText, markup: this.outerHTML,
        values: Array.from(doc.querySelectorAll('input,textarea,select')).map(e =>
            [e.value, e.checked, e.selectedIndex]),
        target: [this.isConnected, this.matches(':disabled'), this.readOnly, this.tagName,
            this.type, this.value, this.textContent, rect.width, rect.height]
    });
    return state.length <= 1000000 ? state : null;
}"""


# These read the kept text of opened pages and never touch the browser.
_NO_MORE_WAITING = (
    "Do not wait: later checks start by themselves. Finish now with what is known; if you just "
    "planned a check, tell the user when it runs."
)
# Without this, the model tends to do at once what the user wanted done later.
_PLANNED_FOR_LATER = (
    "Not done: you planned the later part, and it is not due yet. Do not carry it out now. Finish "
    "by telling the user when it runs. If something they wanted now is still open, say so."
)
_LONG_WAIT_SECONDS = 30
_PLAN_INSTEAD = (
    "Not waited. If the user named this delay (“in two minutes”) or it is long, plan the rest with "
    "check_later and finish, so that they can go on working. Otherwise wait again."
)
_COUNTS_AS_DONE = (
    "That part counts as done: finish with success true and tell the user when it runs, unless "
    "something they wanted now is still missing."
)
_PAGE_TEXT_TOOLS = frozenset({"rank_values", "tabulate_pages", "recall_pages"})
_PAGE_INPUTS = frozenset({"click", "input", "select_dropdown", "send_keys"})
_PAGE_CHANGING_TOOLS = frozenset(
    {"fill_form", "product_options", "upload_attachment", "visit_pages"}
)
# A whole table must survive the summarizing of older steps.
_PAGE_TEXT_MEMORY_CHARS = 6_000


class ActionNotifier(Protocol):
    async def __call__(
        self,
        kind: str,
        operation: str,
        label: str,
        url: str | None,
        verified: bool | None,
        error: str | None,
    ) -> None: ...


@dataclass
class InteractionPolicy:
    goal: str
    approve: ApprovalHandler | None = None
    blocked_reason: str | None = None
    blocked_phase: str = "approval"
    native_fields: bool = False
    values_by_label: dict[str, str] | None = None
    source: SourceTransfer | None = None
    model_authored: bool = False
    public_goal: str = ""
    notify: ActionNotifier | None = None
    secrets: set[str] = field(default_factory=set[str])
    search_engine: str = "google"
    last_action: str | None = None
    identical_actions: int = 0
    local_path: LocalPathRunner | None = None
    declined: bool = False
    evidence: EvidenceLog | None = None
    attachments: Attachments | None = None
    # The questions listed last; the numbers in later answers refer to it.
    form: FormPage | None = None
    # The next reply probably answers that list, so it is worth listening to.
    form_unanswered: bool = False
    ahead: AnswersAhead | None = None
    check_later: CheckLater | None = None
    # The planned occurrence this task carries out, if it is one.
    check: CheckRun | None = None
    # Confirmations of checks planned in this task, shown to the judge.
    planned: list[str] = field(default_factory=list[str])
    plans: list[tuple[CheckRequest, datetime]] = field(
        default_factory=list[tuple[CheckRequest, datetime]]
    )
    # Seconds the agent may still wait by itself; None sets no limit besides the task's own.
    # The program waits for planned checks, so nothing is gained by sitting on a page.
    wait_allowance: int | None = None
    waited: int = 0

    def should_plan_instead(self, seconds: int) -> bool:
        """Say once, not more: some pages really need a longer wait."""
        before, self.waited = self.waited, self.waited + seconds
        return self.check_later is not None and before <= _LONG_WAIT_SECONDS < self.waited

    def take_wait(self, seconds: int) -> int:
        if self.wait_allowance is None:
            return seconds
        granted = max(0, min(seconds, self.wait_allowance))
        self.wait_allowance -= granted
        return granted

    # (file, website) pairs approved but not sent yet, so a corrected attempt does not ask twice.
    approved_uploads: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])

    def repeats_without_progress(self, signature: str) -> bool:
        """Stagnation guard: the same action on the same unchanged page (principle 9)."""
        if signature == self.last_action:
            self.identical_actions += 1
        else:
            self.last_action, self.identical_actions = signature, 1
        return self.identical_actions > MAX_IDENTICAL_ACTIONS

    def redact(self, text: str) -> str:
        for secret in sorted(self.secrets, key=len, reverse=True):
            if secret:
                from urllib.parse import quote, quote_plus

                for encoded in {secret, quote(secret, safe=""), quote_plus(secret, safe="")}:
                    text = text.replace(encoded, "••••")
        return text

    async def event(
        self,
        kind: str,
        operation: str,
        label: str,
        url: str | None,
        verified: bool | None = None,
        error: str | None = None,
    ) -> None:
        if self.notify is not None:
            await self.notify(
                kind,
                operation,
                self.redact(label)[:160],
                self.redact(url) if url else None,
                verified,
                self.redact(error)[:300] if error else None,
            )


@dataclass(frozen=True)
class _ApprovalTarget:
    identity: tuple[int, str, str | None]
    fingerprint: str
    label: str
    url: str
    epoch: float


async def _target_state(
    browser: Any,
    index: int,
    *,
    text_input: bool,
    native_fields: bool = False,
    state_script: str = _APPROVAL_STATE,
) -> _ApprovalTarget | None:
    """Refresh the upstream selector map and bind approval to the exact live node/page."""
    await browser.get_browser_state_summary(include_screenshot=False, cached=False)
    node = await browser.get_element_by_index(index)
    page = await browser.get_current_page()
    if node is None or page is None:
        return None
    # The pinned actor resolves backend IDs through frontend node IDs. Chromium
    # requires this document request first; keep transport ownership upstream.
    await browser.cdp_client.send.DOM.getDocument(session_id=await page.session_id)
    element = await page.get_element(node.backend_node_id)
    raw = await element.evaluate(state_script)
    if not raw or raw == "null":
        return None
    data = json.loads(raw)
    target = data["target"]
    if not target[0] or target[1] or target[2] or target[7] <= 0 or target[8] <= 0:
        return None
    input_types = {"text", "search", "email", "tel", "url", "textarea"}
    if native_fields:
        input_types.add("date")
    if text_input and (target[3] not in {"INPUT", "TEXTAREA"} or target[4] not in input_types):
        return None
    # General permits ordinary main-document text fields; Fast explicitly opts
    # into native dates. Files, credentials and rich editors remain excluded.
    label = (
        (node.ax_node.name if node.ax_node is not None else None)
        or node.attributes.get("aria-label")
        or node.attributes.get("name")
        or node.tag_name
    )
    identity = (node.backend_node_id, str(node.target_id), node.frame_id)
    return _ApprovalTarget(
        identity,
        hashlib.sha256(raw.encode()).hexdigest(),
        str(label)[:120],
        data["url"],
        data["documentEpoch"],
    )


# Cheap, in-page progress fingerprint for the stagnation guard. Hashing happens
# in the page, so a few bytes cross the relay instead of the whole document.
_PAGE_FINGERPRINT = """() => {
    const doc = this.ownerDocument;
    const values = Array.from(doc.querySelectorAll('input,textarea,select'), e =>
        e.type === 'password' ? '' : `${e.value}|${e.checked}|${e.selectedIndex}`).join(',');
    const text = [doc.location.href, doc.body ? doc.body.innerText : '', values,
                  this.outerHTML, this.isConnected].join('\\u0001');
    let hash = 0x811c9dc5;
    for (let i = 0; i < text.length; i++) {
        hash ^= text.charCodeAt(i);
        hash = Math.imul(hash, 0x01000193);
    }
    return `${text.length}:${(hash >>> 0).toString(16)}`;
}"""

# A second identical try is allowed (some controls need it); a third is refused.
MAX_IDENTICAL_ACTIONS = 2

_SEARCH_ENGINE_NAMES = {"google": "Google", "bing": "Bing", "duckduckgo": "DuckDuckGo"}
_MAX_LABEL_CHARS = 160  # EngineEvent.label bound, shared with the panel protocol.


def _bounded_label(text: str) -> str:
    if len(text) <= _MAX_LABEL_CHARS:
        return text
    return text[: _MAX_LABEL_CHARS - 1].rstrip() + "…"


def search_engine_for(policy: InteractionPolicy) -> str:
    """The engine the user named in the task, otherwise the configured one."""
    named = [
        engine
        for engine in ("google", "bing", "duckduckgo")
        if re.search(rf"\b{engine}\b", policy.goal, re.IGNORECASE)
    ]
    return named[0] if len(named) == 1 else policy.search_engine


def _dispatched_tools(policy: InteractionPolicy) -> list[tuple[str, str, type[BaseModel]]]:
    """The tools that ``act_general`` runs itself: name, description and parameters."""
    offered: list[tuple[str, str, type[BaseModel]]] = [
        ("product_options", PRODUCT_OPTIONS_DESCRIPTION, ProductOptionsAction),
        ("fill_form", FILL_FORM_DESCRIPTION, FillFormAction),
    ]
    if policy.evidence is not None:
        offered += [
            ("rank_values", RANK_VALUES_DESCRIPTION, RankValuesAction),
            ("tabulate_pages", TABULATE_PAGES_DESCRIPTION, TabulatePagesAction),
            ("recall_pages", RECALL_PAGES_DESCRIPTION, RecallPagesAction),
        ]
    if policy.attachments is not None:
        offered.append(("download_file", DOWNLOAD_FILE_DESCRIPTION, DownloadFileAction))
        if policy.attachments.files:
            offered += _FILE_TOOLS
    if policy.check_later is not None:
        now = datetime.now().astimezone()
        offered.append(("check_later", check_later_description(now), CheckLaterAction))
    if policy.check is not None and policy.check.repeats:
        offered.append(("stop_checks", STOP_CHECKS_DESCRIPTION, StopChecksAction))
    if policy.local_path is not None:
        offered.append(("visit_pages", VISIT_PAGES_DESCRIPTION, VisitPagesAction))
    return offered


# Offered once the task has a file.
_FILE_TOOLS: tuple[tuple[str, str, type[BaseModel]], ...] = (
    ("read_attachment", READ_ATTACHMENT_DESCRIPTION, ReadAttachmentAction),
    ("upload_attachment", UPLOAD_ATTACHMENT_DESCRIPTION, UploadAttachmentAction),
)


def _declare_tool(tools: Any, name: str, description: str, model: type[BaseModel]) -> None:
    async def dispatched(params: Any) -> None:
        raise RuntimeError(f"{name} is dispatched by the General action policy.")

    dispatched.__name__ = name
    # Upstream reads the parameter model from the signature.
    dispatched.__annotations__ = {"params": model}
    tools.registry.action(
        description, param_model=model, terminates_sequence=name in _PAGE_CHANGING_TOOLS
    )(dispatched)


def _form_filler(policy: InteractionPolicy, browser: Any, url: str | None) -> FormFiller:
    """Choosing answers commits nothing; the form's button is an ordinary click."""

    def refusal(_question: FormQuestion, option: str) -> str | None:
        risk = classify_risk("click", RiskTarget(text=option))
        if risk is None:
            return None
        return f"“{option}” needs the user's approval ({risk[1]}): click it instead."

    async def progress(label: str) -> None:
        await policy.event("action_finished", "fill_form", _bounded_label(label), url, True)

    return FormFiller(browser, refusal, progress)


async def listen_for_answers(policy: InteractionPolicy, browser: Any) -> AnswersAhead | None:
    """Start on the listed form's answers during the model's next reply."""
    if policy.ahead is not None:
        # That reply never became an action, for example because the connection broke.
        await policy.ahead.aclose()
        policy.ahead = None
    form = policy.form
    if form is None or not policy.form_unanswered or policy.planned:
        return None

    async def started() -> None:
        await policy.event("action_started", "fill_form", "Filling in the form", form.url)

    policy.ahead = AnswersAhead(lambda: _form_filler(policy, browser, form.url), form, started)
    return policy.ahead


def navigation_tools(policy: InteractionPolicy | None = None) -> Tools[Any]:
    """Use the official executor; no arbitrary code, keyboard, file or coordinate actions."""
    from browser_use import Tools
    from browser_use.agent.views import ActionResult

    active_policy = policy or InteractionPolicy(goal="")

    class ApprovedTools(Tools[Any]):
        async def act(self, action: Any, browser_session: Any, *args: Any, **kwargs: Any) -> Any:
            if active_policy.model_authored:
                return await self.act_general(action, browser_session, *args, **kwargs)
            payload = action.model_dump(exclude_unset=True, exclude_none=True)
            if len(payload) != 1:
                return self.refuse("Exactly one action may be proposed at a time.")
            navigate = cast(dict[str, object] | None, payload.get("navigate"))
            if isinstance(navigate, dict) and not is_http_url(navigate.get("url")):
                return ActionResult(
                    error="Only HTTP(S) navigation without credentials is permitted."
                )
            if "switch" in payload:
                return await self.switch_owned(payload, browser_session)
            for operation in ("click", "input", "select_dropdown"):
                if operation not in payload:
                    continue
                raw_params = payload[operation]
                if not isinstance(raw_params, dict):
                    return self.refuse("A fresh indexed target is required.")
                params = cast(dict[str, Any], raw_params)
                if type(params.get("index")) is not int:
                    return self.refuse("A fresh indexed target is required.")
                index = params["index"]
                # Capture the proposed identity before refreshing indexes. A new
                # snapshot may assign an old index to a different element.
                proposed = await browser_session.get_element_by_index(index)
                if proposed is None:
                    return self.refuse("The proposed target is unavailable; no action executed.")
                expected: str | None = None
                desired_option: str | None = None
                native_kind = ""
                if operation == "input":
                    text = params.get("text")
                    if (
                        not isinstance(text, str)
                        or not 1 <= len(text) <= 4096
                        or any(
                            ord(character) < 0x20 or ord(character) == 0x7F for character in text
                        )
                        or params.get("clear", True) is not True
                        or not (
                            any(
                                f"{quote}{text}{quote}" in active_policy.goal
                                for quote in ('"', "'")
                            )
                            or (
                                active_policy.source is not None
                                and active_policy.source.matches_input(
                                    proposed.ax_node.name if proposed.ax_node else "",
                                    text,
                                    str(proposed.target_id),
                                )
                            )
                        )
                        or proposed.tag_name not in {"input", "textarea"}
                        or proposed.attributes.get("type", "text").lower()
                        not in (
                            {"text", "search", "email", "tel", "url"}
                            | ({"date"} if active_policy.native_fields else set())
                        )
                    ):
                        return self.refuse(
                            "Text entry requires a quoted task literal and an ordinary text field."
                        )
                    expected = text
                elif operation == "select_dropdown":
                    if not active_policy.native_fields or proposed.tag_name != "select":
                        return self.refuse(
                            "Only explicitly enabled native selections are supported."
                        )
                before = await _target_state(
                    browser_session,
                    index,
                    text_input=operation == "input",
                    native_fields=active_policy.native_fields,
                )
                identity = (proposed.backend_node_id, str(proposed.target_id), proposed.frame_id)
                if before is None or before.identity != identity:
                    return self.refuse("The proposed target changed; no action executed.")
                if operation in {"input", "select_dropdown"}:
                    key = normalize_field_label(before.label)
                    bound = (active_policy.values_by_label or {}).get(key)
                    if active_policy.values_by_label is not None and (
                        bound is None or (operation == "input" and bound != expected)
                    ):
                        return self.refuse(
                            "The proposed input does not match this field's task value."
                        )
                    native = await native_field_state(browser_session, proposed, expected)
                    if native is None:
                        return self.refuse(
                            "Native field state is unavailable or exceeds its bounds."
                        )
                    if native.disabled or native.read_only:
                        return self.refuse("The native field is disabled or read-only.")
                    native_kind = native.kind
                    if operation == "input":
                        if native.kind == "date":
                            try:
                                validate_native_date(str(expected))
                            except TaskLiteralError as error:
                                return self.refuse(str(error))
                        if native.proposed_valid is not True:
                            return self.refuse(
                                "The requested value violates native field constraints."
                            )
                    else:
                        desired_option = bound
                        choice = resolve_native_option(native, bound) if bound is not None else None
                        if choice is None or params.get("text") != choice[0]:
                            return self.refuse(
                                "The requested native option is missing or ambiguous."
                            )
                        expected = choice[1].value
                source_required = active_policy.source is not None and (
                    operation == "click"
                    or normalize_field_label(before.label) == active_policy.source.destination_label
                )
                if source_required and active_policy.source is not None:
                    if not await active_policy.source.verify(browser_session):
                        return self.refuse("The supporting source is no longer verified.")
                if active_policy.approve is None or not await active_policy.approve(
                    ActionApproval(
                        action="select option" if operation == "select_dropdown" else operation,
                        target=before.label,
                    )
                ):
                    return self.refuse(
                        "The pending action was denied, stopped or not approved in time."
                    )
                if source_required and active_policy.source is not None:
                    if not await active_policy.source.verify(browser_session):
                        return self.refuse("The supporting source changed during approval.")
                after = await _target_state(
                    browser_session,
                    index,
                    text_input=operation == "input",
                    native_fields=active_policy.native_fields,
                )
                if after is None or (
                    after.identity != before.identity or after.fingerprint != before.fingerprint
                ):
                    return self.refuse(
                        "The page or target changed during approval; no action executed."
                    )
                result = await cast(Any, super()).act(action, browser_session, *args, **kwargs)
                if expected is not None and not result.error:
                    native, reacquired = await post_native_field_state(
                        browser_session,
                        proposed,
                        label=before.label,
                        url=before.url,
                        epoch=before.epoch,
                        kind=native_kind,
                    )
                    choice = (
                        resolve_native_option(native, desired_option)
                        if native is not None and desired_option is not None
                        else None
                    )
                    if (
                        native is None
                        or native.value != expected
                        or not native.valid
                        or (
                            desired_option is not None
                            and (choice is None or not choice[1].selected)
                        )
                    ):
                        return self.refuse(
                            "The requested field value or selected option was not verified.",
                            executed=True,
                            reacquired=reacquired,
                        )
                    result.metadata = {
                        **(result.metadata or {}),
                        "browski_verified": True,
                        "browski_reacquired": reacquired,
                    }
                    if source_required and active_policy.source is not None:
                        if not await active_policy.source.verify(browser_session):
                            return self.refuse(
                                "The supporting source changed during input; "
                                "its result is unverified.",
                                executed=True,
                            )
                return result
            return await cast(Any, super()).act(action, browser_session, *args, **kwargs)

        async def switch_owned(self, payload: dict[str, Any], browser_session: Any) -> Any:
            switch = cast(dict[str, object] | None, payload.get("switch"))
            if isinstance(switch, dict):
                tab_id = switch.get("tab_id")
                matches = [
                    target
                    for target in browser_session.get_page_targets()
                    if isinstance(tab_id, str)
                    and 1 <= len(tab_id) <= 100
                    and str(target.target_id).endswith(tab_id)
                ]
                if len(matches) != 1:
                    return ActionResult(
                        error="The owned tab target is unavailable or ambiguous.",
                        metadata={"browski_executed": False},
                    )
                from browser_use.actor.page import Page

                target_id = str(matches[0].target_id)
                evidence = await read_page_evidence(Page(browser_session, target_id))
                if not is_http_url(evidence.url):
                    return ActionResult(
                        error="Only owned HTTP(S) task tabs may be selected.",
                        metadata={"browski_executed": False},
                    )
                try:
                    await focus_owned_tab(browser_session, OwnedTab(target_id, evidence))
                except TabStateChanged as changed:
                    return ActionResult(
                        error="The owned tab focus was not verified.",
                        metadata={"browski_executed": changed.invoked},
                    )
                return ActionResult(
                    extracted_content=f"Selected owned tab {target_id[-4:]}.",
                    metadata={"browski_executed": True, "browski_verified": True},
                )

        async def act_general(self, action: Any, browser: Any, *args: Any, **kwargs: Any) -> Any:
            """Rebind every mutation; reserve approval for consequential actions."""
            payload = action.model_dump(exclude_unset=True, exclude_none=True)
            if len(payload) != 1:
                return self.refuse("Exactly one action may be proposed at a time.")
            operation, params = next(iter(payload.items()))
            if operation == "search":
                # Upstream prefers DuckDuckGo to dodge captchas in throwaway
                # browsers; in the user's own profile the configured engine fits.
                params = {**params, "engine": search_engine_for(active_policy)}
                action = cast(Any, type(action)).model_validate({"search": params})
            if operation in {"evaluate", "upload_file"}:
                return self.refuse("This action is unavailable under the browser policy.")
            if operation == "navigate" and not is_http_url(params.get("url")):
                return self.refuse("Only HTTP(S) navigation without credentials is permitted.")
            if active_policy.planned and operation in _PAGE_INPUTS | _PAGE_CHANGING_TOOLS:
                return ActionResult(extracted_content=_PLANNED_FOR_LATER)
            target: RiskTarget | None = None
            before: _ApprovalTarget | None = None
            index = params.get("index")
            if operation in _PAGE_INPUTS:
                if operation == "send_keys":
                    index = await self.focused_index(browser)
                if type(index) is not int:
                    return self.refuse(
                        "A fresh indexed target is required; observe the page again.",
                        phase="freshness",
                    )
                # Classify on the element the agent observed. The expensive fresh
                # capture and page binding are reserved for risky actions below.
                proposed = await browser.get_element_by_index(index)
                page = await browser.get_current_page()
                if proposed is None or page is None:
                    return self.refuse(
                        "The proposed target changed; observe the page again.", phase="freshness"
                    )
                identity = (proposed.backend_node_id, str(proposed.target_id), proposed.frame_id)
                await browser.cdp_client.send.DOM.getDocument(session_id=await page.session_id)
                try:
                    element = await page.get_element(proposed.backend_node_id)
                    target = RiskTarget.model_validate_json(
                        await element.evaluate(RISK_TARGET_SCRIPT)
                    )
                    fingerprint = str(await element.evaluate(_PAGE_FINGERPRINT))
                except Exception:
                    return self.refuse(
                        "The proposed target changed; observe the page again.", phase="freshness"
                    )
                # A script link runs the page's own handler, exactly like a button does.
                script_link = target.href.strip().casefold().startswith("javascript:")
                if (target.href and not script_link and not is_http_url(target.href)) or (
                    target.form_action
                    and not is_http_url(target.form_action)
                    and (operation == "send_keys" or target.input_type == "submit")
                ):
                    return self.refuse("Only HTTP(S) navigation without credentials is permitted.")
                # The fingerprint covers the URL, page text, form values and target,
                # so an identical signature means nothing changed since the last try.
                signature = json.dumps([operation, identity, fingerprint, params.get("text")])
                if active_policy.repeats_without_progress(signature):
                    return self.refuse(
                        f"“{target.label}” was already tried {MAX_IDENTICAL_ACTIONS} times "
                        "without changing the page. Choose a different element (for example "
                        "the option itself rather than its heading), scroll, or read the page.",
                        phase="stagnation",
                    )
                if operation == "send_keys" and target.sensitive:
                    keys = str(params.get("keys", ""))
                    safe_keys = {
                        "Enter",
                        "Return",
                        "Tab",
                        "Shift+Tab",
                        "Backspace",
                        "Delete",
                        "Control+a",
                        "Control+A",
                        "Ctrl+A",
                    }
                    if keys not in safe_keys:
                        active_policy.secrets.add(keys)
                        return self.refuse("Use the input action for sensitive text entry.")
                if operation == "input" and target.sensitive:
                    text = params.get("text", "")
                    active_policy.secrets.add(text)
                    # Upstream marks substituted secrets sensitive and omits their
                    # values from action results and typing logs.
                    safe_payload = {
                        "input": {**params, "text": "<secret>browski_sensitive</secret>"}
                    }
                    action = cast(Any, type(action)).model_validate(safe_payload)
                    kwargs["sensitive_data"] = {"browski_sensitive": text}
                if identity[1] == str(browser.agent_focus_target_id):
                    # Before an approval too: the cursor rests on what it asks about.
                    await show_pointer(
                        browser,
                        await page.session_id,
                        backend_node_id=proposed.backend_node_id,
                        press=operation in {"input", "select_dropdown"},
                    )
                risk = classify_risk(operation, target, keys=params.get("keys", ""))
                if risk is not None:
                    # Bind the approval to the exact live node and page state.
                    before = await _target_state(
                        browser, index, text_input=False, state_script=_SECTION_APPROVAL_STATE
                    )
                    if before is None or before.identity != identity:
                        return self.refuse(
                            "The proposed target changed; observe the page again.",
                            phase="freshness",
                        )
                    reason = risk[1]
                    if active_policy.approve is None:
                        return self.refuse(
                            f"Approval is required: {reason}; choose another approach or finish."
                        )
                    approved = await active_policy.approve(
                        ActionApproval(action=operation, target=target.label, reason=reason)
                    )
                    if not approved:
                        active_policy.declined = True
                        return self.refuse(
                            f"The user declined: {reason}; choose another approach or finish"
                        )
                    after = await _target_state(
                        browser, index, text_input=False, state_script=_SECTION_APPROVAL_STATE
                    )
                    if (
                        after is None
                        or after.identity != before.identity
                        or after.fingerprint != before.fingerprint
                    ):
                        return self.refuse(
                            "The page or target changed during approval; observe the page again.",
                            phase="freshness",
                        )
                    if operation == "send_keys" and await self.focused_index(browser) != index:
                        return self.refuse(
                            "The focused field changed during approval; observe the page again.",
                            phase="freshness",
                        )
            page = await browser.get_current_page()
            url = (
                target.page_url
                if target is not None
                else str(params["url"])
                if operation == "navigate"
                else (await read_page_evidence(page)).url
                if page
                else None
            )
            if operation == "wait" and active_policy.wait_allowance is None:
                if active_policy.should_plan_instead(int(params.get("seconds", 3))):
                    return ActionResult(
                        extracted_content=_PLAN_INSTEAD, long_term_memory=_PLAN_INSTEAD
                    )
            elif operation == "wait":
                seconds = active_policy.take_wait(int(params.get("seconds", 3)))
                if seconds == 0:
                    return ActionResult(extracted_content=_NO_MORE_WAITING)
                params = {**params, "seconds": seconds}
                action = cast(Any, type(action)).model_validate({"wait": params})
            label = self.action_label(operation, params, target)
            if operation == "download_file" and type(index) is int:
                node = await browser.get_element_by_index(index)
                name = node.ax_node.name if node is not None and node.ax_node is not None else ""
                if name:
                    label = _bounded_label(f"Downloading “{' '.join(name.split())}”")
            if operation == "switch":
                matches = [
                    t
                    for t in browser.get_page_targets()
                    if str(t.target_id).endswith(str(params.get("tab_id", "")))
                ]
                if len(matches) == 1:
                    label = _bounded_label(f"Switched to tab “{matches[0].title}”")
            ahead = active_policy.ahead
            if operation != "fill_form" or ahead is None or not ahead.announced:
                await active_policy.event("action_started", operation, label, url)
            result: Any
            if operation == "switch":
                result = await self.switch_owned(payload, browser)
            elif operation == "navigate":
                result = await self.navigate_fast(params, browser)
            elif operation == "visit_pages":
                # Not through the upstream executor: its 180 s action timeout would
                # include time spent waiting for the user to approve a nested click.
                result = await self.visit_pages(params, browser)
            elif operation == "product_options":
                result = await self.product_options(params, browser)
            elif operation == "fill_form":
                result = await self.fill_form(params, browser, url)
            elif operation == "check_later":
                result = await self.check_later(params, browser)
            elif operation == "stop_checks":
                result = self.stop_checks(params)
            elif operation == "read_attachment":
                result = await self.read_attachment(params)
            elif operation == "download_file":
                result = await self.download_file(params, browser)
            elif operation == "upload_attachment":
                result = await self.upload_attachment(params, browser)
            elif operation in _PAGE_TEXT_TOOLS:
                result = await self.use_page_text(operation, params, browser)
            else:
                focused = browser.agent_focus_target_id
                result = await cast(Any, super()).act(action, browser, *args, **kwargs)
                if operation == "click" and browser.agent_focus_target_id != focused:
                    # Otherwise the next decision looks at an empty page and only waits.
                    await wait_until_shown(browser)
            active_policy.blocked_reason = None
            # An executor return is an action result, not independent outcome
            # proof. Only the owned-tab verifier can set verified here.
            metadata = cast(dict[str, object], result.metadata or {})
            verified = metadata.get("browski_verified")
            # Some actions only know afterwards what they handled.
            label = _bounded_label(str(metadata.get("browski_label", label)))
            await active_policy.event(
                "browser_failed" if result.error else "action_finished",
                operation,
                label,
                url,
                False if result.error else True if verified is True else None,
                result.error,
            )
            return result

        async def navigate_fast(self, params: dict[str, Any], browser: Any) -> ActionResult:
            """Navigate once the document is parsed rather than fully loaded.

            Upstream waits for the load event (every image, ad and tracker) and then
            captures the page a second time for a blank-page check; the agent's next
            step observes the page anyway. Measured on store pages this saved
            seconds per navigation. The HTTP(S) policy check has already run.
            """
            from browser_use.browser.events import NavigateToUrlEvent

            url = str(params["url"])
            new_tab = bool(params.get("new_tab"))
            try:
                event = browser.event_bus.dispatch(
                    NavigateToUrlEvent(url=url, new_tab=new_tab, wait_until="domcontentloaded")
                )
                await event
                await event.event_result(raise_if_any=True, raise_if_none=False)
            except Exception as error:
                return ActionResult(
                    error=f"Navigation to {url} failed ({type(error).__name__}); try another page."
                )
            memory = f"Opened new tab with URL {url}" if new_tab else f"Navigated to {url}"
            return ActionResult(extracted_content=memory, long_term_memory=memory)

        async def use_page_text(
            self, operation: str, params: dict[str, Any], browser: Any
        ) -> ActionResult:
            """Answer from the kept text of every page this task has opened."""
            log = active_policy.evidence
            if log is None:
                return self.refuse("The text of opened pages is unavailable.")
            page = await browser.get_current_page()
            if page is not None:
                current = await read_page_text(page)
                log.record_page(current.url, current.title, current.text)
            if operation == "tabulate_pages":
                answer = log.tabulate(TabulatePagesAction.model_validate(params))
            elif operation == "recall_pages":
                answer = log.recall(RecallPagesAction.model_validate(params))
            else:
                answer = log.rank(RankValuesAction.model_validate(params))
            return ActionResult(
                extracted_content=answer,
                long_term_memory=answer[:_PAGE_TEXT_MEMORY_CHARS],
                include_extracted_content_only_once=len(answer) > _PAGE_TEXT_MEMORY_CHARS,
            )

        async def product_options(self, params: dict[str, Any], browser: Any) -> ActionResult:
            """Set options that carry no risk by themselves; the rest need a normal click."""

            def refusal(_group: OptionGroup, option: ScannedOption) -> str | None:
                risk = classify_risk("click", RiskTarget(text=option.name))
                if risk is None:
                    return None
                return f"“{option.name}” needs the user's approval ({risk[1]}): click it instead."

            try:
                chosen = await ProductConfigurator(browser, refusal).run(
                    ProductOptionsAction.model_validate(params)
                )
            except (RuntimeError, ValueError, TimeoutError) as error:
                return ActionResult(error=f"{error} Read the page and click the options instead.")
            if chosen.error is not None:
                return ActionResult(error=chosen.error)
            if active_policy.evidence is not None:
                active_policy.evidence.record_configuration(chosen.record)
            return ActionResult(
                extracted_content=chosen.summary,
                long_term_memory=chosen.record,
                include_extracted_content_only_once=True,
            )

        async def fill_form(
            self, params: dict[str, Any], browser: Any, url: str | None
        ) -> ActionResult:
            action = FillFormAction.model_validate(params)
            ahead, active_policy.ahead = active_policy.ahead, None
            given = await ahead.finish() if ahead is not None else {}
            try:
                form = await _form_filler(active_policy, browser, url).run(
                    action, active_policy.form, given
                )
            except (RuntimeError, ValueError, TimeoutError) as error:
                return ActionResult(error=f"{error} Use the ordinary actions for this form.")
            active_policy.form = form.page or active_policy.form
            active_policy.form_unanswered = form.page is not None and not form.record
            if form.error is not None:
                return ActionResult(error=form.error)
            if active_policy.evidence is not None and form.record:
                active_policy.evidence.record_configuration(form.record)
            summary = form.summary
            if form.press is not None and form.page is not None:
                problem = await self.press_form_button(form.press, browser)
                pressed = f"“{form.press}”"
                if problem is None:
                    await wait_for_next_page(browser, form.page)
                    if action.afterwards and await self.press_if_shown(action.afterwards, browser):
                        pressed += f" and on the next page “{action.afterwards}”"
                summary += (
                    f"\n{problem or f'Then pressed {pressed}; check what the page shows now.'}"
                )
            return ActionResult(
                extracted_content=summary,
                long_term_memory=form.record or None,
                include_extracted_content_only_once=True,
            )

        async def press_form_button(self, name: str, browser: Any) -> str | None:
            """Press it like any other button, so risky ones still ask; the problem, if any."""
            node_id = await (await FormPageCalls.open(browser)).button(name)
            await browser.get_browser_state_summary(include_screenshot=False, cached=False)
            index = next(
                (
                    number
                    for number, node in (await browser.get_selector_map()).items()
                    if node.backend_node_id == node_id
                ),
                None,
            )
            if index is None:
                return f"“{name}” could not be reached; press it yourself."
            error = await self.press(index, browser)
            return f"“{name}” was not pressed: {error}" if error else None

        async def press_if_shown(self, name: str, browser: Any) -> bool:
            """Press the page's only control with this name, under the normal click policy."""
            await browser.get_browser_state_summary(include_screenshot=False, cached=False)
            wanted = " ".join(name.casefold().split())
            found = [
                index
                for index, node in (await browser.get_selector_map()).items()
                if node.ax_node is not None
                and " ".join((node.ax_node.name or "").casefold().split()) == wanted
            ]
            return len(found) == 1 and await self.press(found[0], browser) is None

        async def check_later(self, params: dict[str, Any], browser: Any) -> ActionResult:
            """Hand a later check to the caller, tied to the page the agent is on."""
            if active_policy.check_later is None:
                return self.refuse("Nothing can be planned for later here.")
            action = CheckLaterAction.model_validate(params)
            now = datetime.now().astimezone()
            page = await browser.get_current_page()
            address = str(await page.get_url()) if page is not None else ""
            try:
                request = CheckRequest(
                    title=action.title.strip(),
                    task=action.task.strip(),
                    due=due_time(action, now),
                    every=(
                        timedelta(minutes=action.repeat_every_minutes)
                        if action.repeat_every_minutes is not None and action.times > 1
                        else None
                    ),
                    times=action.times,
                    until=action.until.strip(),
                    page_url=address if is_http_url(address) else "",
                    target_id=browser.agent_focus_target_id,
                )
                files = self.files_for_later(action)
                request = replace(request, files=files)
                if any(is_same_plan(plan, request, now) for plan in active_policy.plans):
                    return self.refuse(f"Nothing added, this is already planned. {_COUNTS_AS_DONE}")
                if files and action.upload_files:
                    if not is_http_url(address):
                        return self.refuse("Be on the web page that gets the files, then plan it.")
                    host = urlsplit(address).hostname or address
                    names = ", ".join(path.name for path in files)
                    when = f"{request.due.astimezone(now.tzinfo):%H:%M}"
                    repeats = f", up to {request.times} times" if request.times > 1 else ""
                    refusal = await self.approve_upload(
                        names, host, f"Sending your file to this website at {when}{repeats}"
                    )
                    if refusal is not None:
                        return refusal
                    request = replace(request, upload_host=host)
                await active_policy.check_later(request)
            except (CheckTimeError, CheckLimitError, AttachmentError) as error:
                return ActionResult(error=str(error))
            plan = describe_plan(request, now)
            active_policy.planned.append(plan)
            active_policy.plans.append((request, now))
            active_policy.wait_allowance = 0
            return ActionResult(extracted_content=plan, long_term_memory=plan)

        def files_for_later(self, action: CheckLaterAction) -> tuple[Path, ...]:
            attachments = active_policy.attachments
            if attachments is None or not (attachments.files or action.files):
                return ()
            if action.files is None:
                raise AttachmentError(
                    "The later task starts without this task's files "
                    f"({', '.join(f'“{name}”' for name in attachments.files)}). Name the ones it "
                    "needs in files, or give files as []."
                )
            return tuple(dict.fromkeys(attachments.find(name) for name in action.files))

        async def approve_upload(self, names: str, host: str, reason: str) -> ActionResult | None:
            """Ask the user; the refusal if the files may not go to this website."""
            if active_policy.approve is None:
                return self.refuse(f"Approval is required: {reason}.")
            if await active_policy.approve(
                ActionApproval(
                    action="upload", target=_bounded_label(f"{names} to {host}"), reason=reason
                )
            ):
                return None
            active_policy.declined = True
            return self.refuse(f"The user declined to upload {names} to {host}.")

        async def download_file(self, params: dict[str, Any], browser: Any) -> ActionResult:
            """Keep a file from the page for this task, and give the user a copy."""
            files = active_policy.attachments
            if files is None:
                return self.refuse("Files cannot be downloaded here.")
            request = DownloadFileAction.model_validate(params)
            try:
                downloaded = await download_file(
                    browser, request.index, lambda: self.press(request.index, browser)
                )
                path = files.keep(downloaded.name, downloaded.data)
            except (PageFileError, AttachmentError, TimeoutError) as error:
                return ActionResult(error=str(error) or "The download took too long.")
            for name, description, model in _FILE_TOOLS:
                if name not in self.registry.registry.actions:
                    _declare_tool(self, name, description, model)
            copy = (
                "The user also has it in the Downloads folder."
                if downloaded.in_downloads
                else "Chrome did not confirm a copy in the user's Downloads folder."
            )
            done = (
                f"Downloaded “{path.name}” ({len(downloaded.data):,} bytes). {copy} Read it with "
                "read_attachment or give it to a website with upload_attachment."
            )
            return ActionResult(
                extracted_content=done,
                long_term_memory=done,
                metadata={"browski_label": f"Downloaded “{path.name}”"},
            )

        async def press(self, index: int | None, browser: Any) -> str | None:
            """A click under the normal policy, for tools that need one; its error, if any."""
            model = cast(Any, self.registry.create_action_model())
            action = model.model_validate({"click": {"index": index}})
            return (await self.act_general(action, browser)).error

        def stop_checks(self, params: dict[str, Any]) -> ActionResult:
            if active_policy.check is None or not active_policy.check.repeats:
                return self.refuse("This task is not a repeating check.")
            active_policy.check.stopped = True
            answer = StopChecksAction.model_validate(params).answer
            # Ends the task like done, so the finding still goes through the judge.
            return ActionResult(is_done=True, success=True, extracted_content=answer)

        async def read_attachment(self, params: dict[str, Any]) -> ActionResult:
            if active_policy.attachments is None:
                return self.refuse("No file is attached to this task.")
            try:
                part = await active_policy.attachments.read(
                    ReadAttachmentAction.model_validate(params)
                )
            except (AttachmentError, TimeoutError) as error:
                return ActionResult(error=str(error) or "The file took too long to read.")
            return ActionResult(
                extracted_content=part.text,
                long_term_memory=part.text[:_PAGE_TEXT_MEMORY_CHARS],
                include_extracted_content_only_once=len(part.text) > _PAGE_TEXT_MEMORY_CHARS,
                images=[image.for_model() for image in part.images] or None,
            )

        async def upload_attachment(self, params: dict[str, Any], browser: Any) -> ActionResult:
            """Send one of the task's files to the current website after the user approved it."""
            request = UploadAttachmentAction.model_validate(params)
            if active_policy.attachments is None:
                return self.refuse("No file is attached to this task.")
            try:
                path = active_policy.attachments.find(request.file)
            except AttachmentError as error:
                return ActionResult(error=str(error))
            page = await browser.get_current_page()
            address = str(await page.get_url()) if page is not None else ""
            if not is_http_url(address):
                return self.refuse("Files can only be uploaded to an open web page.")
            host = urlsplit(address).hostname or address
            try:
                if held := await already_held(browser, path, request.index):
                    return ActionResult(extracted_content=held, long_term_memory=held)
            except (PageFileError, TimeoutError) as error:
                return ActionResult(error=str(error) or "The page did not respond in time.")
            if (path.name, host) not in active_policy.approved_uploads:
                refusal = await self.approve_upload(
                    path.name, host, "Sending your file to this website"
                )
                if refusal is not None:
                    return refusal
                active_policy.approved_uploads.add((path.name, host))
                current = await browser.get_current_page()
                if current is None or str(await current.get_url()) != address:
                    return self.refuse(
                        "The page changed during approval; observe the page again.",
                        phase="freshness",
                    )

            try:
                done = await upload_file(
                    browser, path, request.index, lambda: self.press(request.index, browser)
                )
            except (PageFileError, TimeoutError) as error:
                return ActionResult(error=str(error) or "The page did not respond in time.")
            active_policy.approved_uploads.discard((path.name, host))
            return ActionResult(extracted_content=done, long_term_memory=done)

        async def visit_pages(self, params: dict[str, Any], browser: Any) -> ActionResult:
            runner = active_policy.local_path
            if runner is None:
                return self.refuse("Visiting several pages at once is unavailable.")
            create_action = cast(Any, self.registry.create_action_model())
            act = self.act_general

            class PolicyActions:
                async def click(self, backend_node_id: int) -> str | None:
                    await browser.get_browser_state_summary(include_screenshot=False, cached=False)
                    selectors = await browser.get_selector_map()
                    index = next(
                        (
                            index
                            for index, node in selectors.items()
                            if node.backend_node_id == backend_node_id
                        ),
                        None,
                    )
                    if index is None:
                        return "The chosen link is not clickable in the current view."
                    return await self._run({"click": {"index": index}})

                async def open(self, url: str) -> str | None:
                    return await self._run({"navigate": {"url": url, "new_tab": False}})

                async def _run(self, action: dict[str, dict[str, Any]]) -> str | None:
                    result = await act(create_action.model_validate(action), browser)
                    return result.error

            try:
                path = await runner.run(
                    VisitPagesAction.model_validate(params), browser, PolicyActions()
                )
            except (RuntimeError, ValueError, TimeoutError) as error:
                return ActionResult(
                    error=f"Visiting pages failed ({type(error).__name__}); open them one by one."
                )
            if path.error is not None:
                return ActionResult(error=path.error)
            return ActionResult(
                extracted_content=f"{path.summary}\n{path.page_text}".strip(),
                long_term_memory=path.summary,
                include_extracted_content_only_once=bool(path.page_text),
            )

        async def focused_index(self, browser: Any, *, refresh: bool = False) -> int | None:
            """Index of the focused field; refreshes the page map only when it is missing."""
            if refresh:
                await browser.get_browser_state_summary(include_screenshot=False, cached=False)
            page = await browser.get_current_page()
            if page is None:
                return None
            # Resolve the actual focused node, not a previously focused selector.
            session_id = await page.session_id
            result = await browser.cdp_client.send.Runtime.evaluate(
                params={"expression": "document.activeElement", "returnByValue": False},
                session_id=session_id,
            )
            object_id = result.get("result", {}).get("objectId")
            if not object_id:
                return None
            try:
                described = await browser.cdp_client.send.DOM.describeNode(
                    params={"objectId": object_id}, session_id=session_id
                )
                backend_id = described["node"]["backendNodeId"]
            finally:
                await browser.cdp_client.send.Runtime.releaseObject(
                    params={"objectId": object_id}, session_id=session_id
                )
            selectors = await browser.get_selector_map()
            found = next(
                (i for i, node in selectors.items() if node.backend_node_id == backend_id), None
            )
            if found is None and not refresh:
                return await self.focused_index(browser, refresh=True)
            return found

        def action_label(
            self, operation: str, params: dict[str, Any], target: RiskTarget | None
        ) -> str:
            # Page labels often carry layout spaces and a trailing colon.
            name = " ".join(target.label.split()).rstrip(" :*") if target is not None else ""
            name = name or "field"
            if operation == "input":
                text = (
                    "••••"
                    if target is not None and target.sensitive
                    else str(params.get("text", ""))[:80]
                )
                return _bounded_label(f"Typed “{text}” into {name}")
            if operation == "click":
                return _bounded_label(f"Clicked “{name}”")
            if operation == "navigate":
                return f"Opened {urlsplit(str(params['url'])).hostname}"
            if operation == "search":
                engine = _SEARCH_ENGINE_NAMES.get(str(params.get("engine")), "the web")
                return _bounded_label(f"Searched {engine} for “{str(params.get('query', ''))}”")
            if operation == "send_keys":
                return f"Pressed {params.get('keys', '')[:60]}"
            if operation == "select_dropdown":
                return _bounded_label(f"Selected an option in {name}")
            if operation == "scroll":
                return "Scrolled down" if params.get("down", True) else "Scrolled up"
            if operation == "switch":
                return f"Switched to tab {params.get('tab_id', '')}"
            if operation == "rank_values":
                return f"Comparing all “{params.get('unit', '')}” values"
            if operation == "visit_pages":
                count = len(params.get("stops", []))
                if params.get("all_pages"):
                    lists = f"{count} lists" if count > 1 else "this list"
                    return f"Visiting every page of {lists}"
                return f"Visiting {count} page{'' if count == 1 else 's'} in one go"
            if operation == "product_options":
                choices = [str(choice["option"]) for choice in params.get("choices", [])]
                if not choices:
                    return "Reading the product options"
                return _bounded_label(f"Choosing {', '.join(choices)}")
            if operation == "fill_form":
                count = len(params.get("answers", []))
                return f"Filling in {count} answers" if count else "Reading the form's questions"
            if operation == "check_later":
                return _bounded_label(f"Planning a check: {params.get('title', '')}")
            if operation == "stop_checks":
                return "Ending the repeated checks"
            if operation == "read_attachment":
                return _bounded_label(f"Reading “{params.get('file', '')}”")
            if operation == "download_file":
                return "Downloading a file from this page"
            if operation == "upload_attachment":
                return _bounded_label(f"Uploading “{params.get('file', '')}”")
            if operation == "tabulate_pages":
                return "Compiling a table from the opened pages"
            if operation == "recall_pages":
                return _bounded_label(f"Looking up “{params.get('text', '')}” in the opened pages")
            return {
                "extract": "Read the page",
                "done": "Prepared the answer",
                "wait": "Waited",
                "go_back": "Went back",
            }.get(operation, "Read the page")

        def refuse(
            self,
            reason: str,
            *,
            executed: bool = False,
            reacquired: bool = False,
            phase: str | None = None,
        ) -> ActionResult:
            active_policy.blocked_reason = reason
            active_policy.blocked_phase = phase or ("verification" if executed else "approval")
            return ActionResult(
                is_done=not active_policy.model_authored,
                success=False if not active_policy.model_authored else None,
                error=reason,
                metadata={"browski_executed": executed, "browski_reacquired": reacquired},
            )

    tools = ApprovedTools()
    if active_policy.model_authored:
        tools.registry.exclude_action("evaluate")
        tools.registry.exclude_action("upload_file")
        for name, description, model in _dispatched_tools(active_policy):
            _declare_tool(tools, name, description, model)
        return tools
    allowed = {"navigate", "go_back", "wait", "scroll", "find_text", "switch", "done"}
    if active_policy.approve is not None:
        allowed.update({"click", "input"})
        if active_policy.native_fields:
            allowed.add("select_dropdown")
    for name in list(tools.registry.registry.actions):
        if name not in allowed:
            tools.registry.exclude_action(name)
    return tools
