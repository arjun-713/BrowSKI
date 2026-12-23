"""Runtime-side validation for the versioned extension control protocol."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Mapping
from typing import TypeGuard, cast
from urllib.parse import urlsplit

from browser_agent.engines.attachments import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS

PROTOCOL_VERSION = 1
DEBUGGER_PROTOCOL_VERSION = 1
MAX_EVENT_ID_LENGTH = 128
MAX_DEBUGGER_CAPABILITIES = 128
MAX_TASK_LENGTH = 4_000
# Base64 of 768 KiB; mirrored in extension/src/attachments.ts.
MAX_CHUNK_CHARS = 1024 * 1024
MAX_MESSAGE_SEQUENCE = (1 << 53) - 1


class ExtensionProtocolError(ValueError):
    """Raised when an extension message is malformed or replayed."""


def _is_record(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _has_only_keys(value: Mapping[str, object], keys: set[str]) -> bool:
    return set(value).issubset(keys)


def _text(
    value: object,
    *,
    maximum: int = 512,
    minimum: int = 1,
) -> TypeGuard[str]:
    return isinstance(value, str) and minimum <= len(value) <= maximum


def _string_list(value: object) -> bool:
    if not _is_list(value) or len(value) > MAX_DEBUGGER_CAPABILITIES:
        return False
    strings: list[str] = []
    for item in value:
        if not _text(item, maximum=128):
            return False
        strings.append(item)
    return len(strings) == len(set(strings))


def _valid_origin(value: object) -> bool:
    if not _text(value, maximum=2_048):
        return False
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme in {"http", "https"}
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
        and parsed.path == ""
        and not parsed.query
        and not parsed.fragment
    )


def _valid_payload(message_type: str, payload: object) -> bool:
    if not _is_record(payload):
        return False
    fields = payload

    match message_type:
        case "extension.hello":
            versions = fields.get("protocolVersions")
            return (
                _has_only_keys(
                    fields,
                    {
                        "protocolVersions",
                        "debuggerProtocolVersion",
                        "debuggerMethods",
                        "debuggerEvents",
                    },
                )
                and _is_list(versions)
                and PROTOCOL_VERSION in versions
                and all(_is_int(version) and version > 0 for version in versions)
                and _is_int(fields.get("debuggerProtocolVersion"))
                and fields["debuggerProtocolVersion"] == DEBUGGER_PROTOCOL_VERSION
                and _string_list(fields.get("debuggerMethods"))
                and _string_list(fields.get("debuggerEvents"))
            )
        case "runtime.snapshot.request":
            sequence = fields.get("afterSequence")
            return (
                _has_only_keys(fields, {"afterSequence"})
                and type(sequence) is int
                and sequence >= 0
            )
        case "runtime.task.submit":
            task = fields.get("task")
            return (
                _has_only_keys(
                    fields, {"sessionId", "task", "startUrl", "verification", "attachments"}
                )
                and _text(fields.get("sessionId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(task, maximum=MAX_TASK_LENGTH)
                and task.strip() == task
                and ("startUrl" not in fields or _valid_page_url(fields["startUrl"]))
                and ("verification" not in fields or _valid_verification(fields["verification"]))
                and ("attachments" not in fields or _valid_attachment_ids(fields["attachments"]))
            )
        case "runtime.check.cancel":
            return _has_only_keys(fields, {"checkId"}) and _text(fields.get("checkId"), maximum=64)
        case "runtime.attachment.chunk":
            size, index = fields.get("size"), fields.get("index")
            return (
                _has_only_keys(fields, {"attachmentId", "name", "size", "index", "data"})
                and _is_attachment_id(fields.get("attachmentId"))
                and _text(fields.get("name"), maximum=160)
                and _is_int(size)
                and 0 < size <= MAX_ATTACHMENT_BYTES
                and _is_int(index)
                and index >= 0
                and _text(fields.get("data"), maximum=MAX_CHUNK_CHARS)
            )
        case "runtime.approval.respond":
            decision = fields.get("decision")
            return (
                _has_only_keys(fields, {"sessionId", "approvalId", "decision"})
                and _text(fields.get("sessionId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(fields.get("approvalId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(decision, maximum=16)
                and decision in {"approve", "deny"}
            )
        case "runtime.task.control":
            return (
                _has_only_keys(fields, {"sessionId", "runId", "control"})
                and _text(fields.get("sessionId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(fields.get("runId"), maximum=MAX_EVENT_ID_LENGTH)
                and fields.get("control") in {"pause", "resume", "stop"}
            )
        case "runtime.credentials.set":
            return (
                _has_only_keys(fields, {"apiKey"})
                and _text(fields.get("apiKey"), maximum=4_096)
                and "\n" not in cast(str, fields["apiKey"])
                and "\r" not in cast(str, fields["apiKey"])
            )
        case "runtime.credentials.clear" | "runtime.credentials.status.request":
            return _has_only_keys(fields, set())
        case "runtime.settings.get":
            return _has_only_keys(fields, set())
        case "runtime.settings.update":
            effort = fields.get("effort")
            privacy_mode = fields.get("privacyMode")
            laya_mode = fields.get("layaMode")
            trace_level = fields.get("traceLevel")
            return (
                _has_only_keys(
                    fields,
                    {
                        "effort",
                        "privacyMode",
                        "layaMode",
                        "traceLevel",
                        "engine",
                        "fastProvider",
                        "textProvider",
                        "allowPaidApi",
                        "textModel",
                        "layaCheckpoint",
                        "jevEndpoint",
                    },
                )
                and isinstance(effort, str)
                and effort in {"none", "low"}
                and isinstance(privacy_mode, str)
                and privacy_mode in {"standard", "privacy_first", "offline"}
                and isinstance(laya_mode, str)
                and laya_mode in {"disabled", "shadow"}
                and isinstance(trace_level, str)
                and trace_level in {"standard", "detailed"}
                and (
                    "engine" not in fields
                    or (
                        isinstance(fields["engine"], str)
                        and fields["engine"] in {"fast", "general", "legacy"}
                    )
                )
                and (
                    "fastProvider" not in fields
                    or (
                        isinstance(fields["fastProvider"], str)
                        and fields["fastProvider"] in {"laya", "jev"}
                    )
                )
                and (
                    "textProvider" not in fields
                    or (
                        isinstance(fields["textProvider"], str)
                        and fields["textProvider"] in {"disabled", "openai"}
                    )
                )
                and ("allowPaidApi" not in fields or type(fields["allowPaidApi"]) is bool)
                and all(
                    key not in fields or _text(fields[key], maximum=1000)
                    for key in ("textModel", "layaCheckpoint", "jevEndpoint")
                )
            )
        case "browser.tab.attached":
            tab_id = fields.get("tabId")
            return (
                _has_only_keys(fields, {"attachmentId", "tabId", "origin", "sessionId"})
                and _text(fields.get("attachmentId"), maximum=MAX_EVENT_ID_LENGTH)
                and _is_int(tab_id)
                and tab_id >= 0
                and _valid_origin(fields.get("origin"))
                and _text(fields.get("sessionId"), maximum=MAX_EVENT_ID_LENGTH)
            )
        case "browser.tab.detached":
            return (
                _has_only_keys(fields, {"attachmentId", "reason"})
                and _text(fields.get("attachmentId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(fields.get("reason"), maximum=1_000)
            )
        case "debugger.command.result":
            common = {"attachmentId", "commandId", "sessionId"}
            has_result = _has_only_keys(fields, common | {"result"})
            has_error = _has_only_keys(fields, common | {"error"})
            return (
                _text(fields.get("attachmentId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(fields.get("commandId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(fields.get("sessionId"), maximum=MAX_EVENT_ID_LENGTH)
                and (
                    (has_result and _is_record(fields.get("result")))
                    or (has_error and _text(fields.get("error"), maximum=1_000))
                )
            )
        case "debugger.event":
            sequence = fields.get("sequence")
            return (
                _has_only_keys(
                    fields, {"attachmentId", "sessionId", "sequence", "method", "params"}
                )
                and _text(fields.get("attachmentId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(fields.get("sessionId"), maximum=MAX_EVENT_ID_LENGTH)
                and type(sequence) is int
                and sequence > 0
                and _text(fields.get("method"), maximum=128)
                and _is_record(fields.get("params"))
            )
        case "browser.event.dropped":
            return (
                _has_only_keys(fields, {"attachmentId", "method", "reason"})
                and _text(fields.get("attachmentId"), maximum=MAX_EVENT_ID_LENGTH)
                and _text(fields.get("method"), maximum=128)
                and _text(fields.get("reason"), maximum=128)
            )
        case _:
            return False


class ExtensionMessageValidator:
    """Validate protocol envelopes and reject duplicate IDs per connection."""

    def __init__(self, *, max_messages: int = 4_096) -> None:
        if max_messages <= 0:
            raise ValueError("message replay window must be greater than zero")
        self._max_messages = max_messages
        self._seen_ids: set[str] = set()
        self._recent_ids: deque[str] = deque()
        self._hello_seen = False
        self._sequenced = False
        self._last_sequence = 0

    @property
    def remembered_message_count(self) -> int:
        """Number of UUIDs retained for duplicate detection on this connection."""
        return len(self._seen_ids)

    def validate(self, value: object) -> dict[str, object]:
        if not _is_record(value):
            raise ExtensionProtocolError("extension message must be an object")
        message = value
        if not _has_only_keys(
            message, {"protocolVersion", "type", "eventId", "sequence", "payload"}
        ):
            raise ExtensionProtocolError("extension message has unexpected envelope fields")
        if (
            type(message.get("protocolVersion")) is not int
            or message["protocolVersion"] != PROTOCOL_VERSION
        ):
            raise ExtensionProtocolError("extension protocol version is unsupported")
        message_type = message.get("type")
        event_id = message.get("eventId")
        if not _text(message_type, maximum=128) or not _text(event_id, maximum=MAX_EVENT_ID_LENGTH):
            raise ExtensionProtocolError("extension message type or event ID is invalid")
        if event_id in self._seen_ids:
            raise ExtensionProtocolError("extension message event ID was already used")
        sequenced = "sequence" in message
        sequence = message.get("sequence")
        if self._hello_seen and sequenced != self._sequenced:
            raise ExtensionProtocolError("extension message sequence mode changed")
        if sequenced and (
            not _is_int(sequence) or not self._last_sequence < sequence <= MAX_MESSAGE_SEQUENCE
        ):
            raise ExtensionProtocolError("extension message sequence is invalid or replayed")
        if not sequenced and len(self._seen_ids) >= self._max_messages:
            raise ExtensionProtocolError("extension message replay window is exhausted")
        if not _valid_payload(message_type, message.get("payload")):
            raise ExtensionProtocolError("extension message payload is invalid")
        if not self._hello_seen and message_type != "extension.hello":
            raise ExtensionProtocolError("extension hello must be the first message")
        if self._hello_seen and message_type == "extension.hello":
            raise ExtensionProtocolError("extension hello may only be sent once per connection")

        # Sequenced connections reject every old packet by its monotonic number.
        # Keep only a bounded UUID window for accidental duplicate-ID detection;
        # browser traffic must not impose a lifetime limit on a healthy session.
        if sequenced:
            if len(self._recent_ids) >= self._max_messages:
                self._seen_ids.remove(self._recent_ids.popleft())
            self._last_sequence = cast(int, sequence)
            self._recent_ids.append(event_id)
        self._seen_ids.add(event_id)
        self._sequenced = sequenced
        self._hello_seen = self._hello_seen or message_type == "extension.hello"
        return message


def _is_attachment_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f-]{36}", value) is not None


def _valid_attachment_ids(value: object) -> bool:
    return (
        _is_list(value)
        and 0 < len(value) <= MAX_ATTACHMENTS
        and all(_is_attachment_id(item) for item in value)
        and len(set(cast(list[str], value))) == len(value)
    )


def _valid_page_url(value: object) -> bool:
    from urllib.parse import urlsplit

    if not _text(value, maximum=2048):
        return False
    if any(ord(character) <= 0x20 or ord(character) == 0x7F for character in value):
        return False
    try:
        parsed = urlsplit(value)
        return bool(
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not parsed.username
            and not parsed.password
        )
    except ValueError:
        return False


def _valid_verification(value: object) -> bool:
    if not _is_record(value):
        return False
    return (
        _has_only_keys(value, {"url", "heading"})
        and _valid_page_url(value.get("url"))
        and _text(value.get("heading"), maximum=200)
    )
