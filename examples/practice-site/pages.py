"""Turns bookings and form values into HTML. Every value from a visitor is escaped here."""

from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from string import Template

from bookings import (
    EXTRAS,
    FIELD_ORDER,
    GST_PERCENT,
    HEARD_OPTIONS,
    MAX_DAYS_AHEAD,
    ROOMS,
    STATES,
    Booking,
    Item,
    Line,
    Quote,
    clock_time,
    grouped,
    long_date,
    price,
    short_date,
)

FOLDER = Path(__file__).resolve().parent / "templates"
FIELDS_WITH_HINTS = {"phone", "start_date", "people", "notes"}


def form_page(values: dict, errors: dict[str, str], today: date) -> str:
    parts: dict[str, str] = {}
    for name in FIELD_ORDER:
        parts[name] = escape(values.get(name, ""))
        parts[f"{name}_error"] = _field_error(name, errors)
        parts[f"{name}_state"] = _field_state(name, errors)
    parts["error_summary"] = _error_summary(errors)
    parts["state_options"] = _options(STATES, values.get("state", ""), "Choose a state")
    parts["heard_options"] = _options(HEARD_OPTIONS, values.get("heard", ""), "Choose one")
    parts["room_choices"] = "".join(
        _choice("radio", "room", room, room.key == values.get("room"), errors) for room in ROOMS
    )
    chosen = values.get("extras", [])
    parts["extra_choices"] = "".join(
        _choice("checkbox", "extras", extra, extra.key in chosen, errors) for extra in EXTRAS
    )
    parts["terms_checked"] = " checked" if values.get("terms") else ""
    parts["first_day"] = today.isoformat()
    parts["last_day"] = (today + timedelta(days=MAX_DAYS_AHEAD)).isoformat()
    parts["quote"] = _quote_from(values)
    parts["prices"] = _prices_json()
    title = "Check the form" if errors else "Book a room for a week"
    return _layout(title, _fill("form.html", parts), "form")


def booking_page(booking: Booking, now: float, delay: float, problem: str = "") -> str:
    details = booking.details
    left = max(0.0, booking.opens_at - now)
    parts = {
        "id": booking.id,
        "number": booking.number,
        "pdf_name": booking.pdf_name,
        "issued": short_date(booking.issued_at.date()),
        "first_name": escape(details.full_name.split()[0]),
        "email": escape(details.email),
        "full_name": escape(details.full_name),
        "company_line": f"{escape(details.company)}<br>" if details.company else "",
        "address": escape(details.address),
        "place": escape(f"{details.city}, {details.state} {details.pin_code}"),
        "phone": escape(details.phone),
        "room": escape(details.room.name),
        "start": long_date(details.start_date),
        "people": _people(details.people),
        "heard": escape(details.heard),
        "notes": escape(details.notes) if details.notes else "None",
        "quote": quote_html(booking.quote),
        "scene": _fill("tide.html", {"rise": f"{_rise(left, delay, booking):.3f}"}),
        "panel": _return_panel(booking, left, delay, problem),
    }
    return _layout(f"Invoice {booking.number}", _fill("booking.html", parts), "booking")


def message_page(title: str, text: str) -> str:
    parts = {"heading": escape(title), "text": escape(text)}
    return _layout(title, _fill("message.html", parts))


def quote_html(quote: Quote) -> str:
    rows = "".join(
        f"<tr><th scope='row'>{escape(line.name)}{_per_person(line)}</th>"
        f"<td>₹{grouped(line.amount)}</td></tr>"
        for line in quote.lines
    )
    return (
        "<table class='quote'><tbody>"
        f"{rows}</tbody><tfoot>"
        f"<tr><th scope='row'>Subtotal</th><td>₹{grouped(quote.subtotal)}</td></tr>"
        f"<tr><th scope='row'>GST {GST_PERCENT}%</th><td>₹{grouped(quote.gst)}</td></tr>"
        f"<tr class='total'><th scope='row'>Total</th><td>₹{grouped(quote.total)}</td></tr>"
        "</tfoot></table>"
    )


def countdown(seconds: float) -> str:
    whole = math.ceil(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def _return_panel(booking: Booking, left: float, delay: float, problem: str) -> str:
    if booking.receipt:
        moment: datetime = booking.receipt.received_at
        return _fill(
            "received.html",
            {
                "number": booking.number,
                "file_name": escape(booking.receipt.file_name),
                "time": f"{clock_time(moment)}, {short_date(moment.date())}",
            },
        )
    is_open = left <= 0
    return _fill(
        "return.html",
        {
            "id": booking.id,
            "pdf_name": booking.pdf_name,
            "opens_in": str(math.ceil(left * 1000)),
            "delay": str(math.ceil(delay * 1000)),
            "countdown": countdown(left),
            "closed_hidden": " hidden" if is_open else "",
            "open_hidden": "" if is_open else " hidden",
            "disabled": "" if is_open else " disabled",
            "problem": escape(problem),
            "problem_hidden": "" if problem else " hidden",
        },
    )


def _rise(left: float, delay: float, booking: Booking) -> float:
    if booking.receipt or left <= 0 or delay <= 0:
        return 1.0
    return max(0.0, 1 - left / delay)


def _field_error(name: str, errors: dict[str, str]) -> str:
    if name not in errors:
        return ""
    return f"<p class='error' id='{name}-error'>{escape(errors[name])}</p>"


def _field_state(name: str, errors: dict[str, str]) -> str:
    described = [f"{name}-hint"] if name in FIELDS_WITH_HINTS else []
    invalid = ""
    if name in errors:
        described.append(f"{name}-error")
        invalid = " aria-invalid='true'"
    by = f" aria-describedby='{' '.join(described)}'" if described else ""
    return by + invalid


def _error_summary(errors: dict[str, str]) -> str:
    if not errors:
        return ""
    count = "one thing" if len(errors) == 1 else f"{len(errors)} things"
    links = "".join(
        f"<li><a href='#{'room-desk' if name == 'room' else name}'>{escape(errors[name])}</a></li>"
        for name in FIELD_ORDER
        if name in errors
    )
    return (
        "<div class='error-summary' role='alert' tabindex='-1' id='error-summary'>"
        f"<h2>Please check {count}</h2><ul>{links}</ul></div>"
    )


def _options(names: tuple[str, ...], chosen: str, empty: str) -> str:
    options = [f"<option value=''>{escape(empty)}</option>"]
    for name in names:
        selected = " selected" if name == chosen else ""
        options.append(f"<option{selected}>{escape(name)}</option>")
    return "".join(options)


def _choice(kind: str, name: str, item: Item, checked: bool, errors: dict[str, str]) -> str:
    unit = "per person" if item.per_person else "per week"
    state = _field_state(name, errors) if kind == "radio" else ""
    required = " required" if kind == "radio" else ""
    return (
        f"<label class='choice' for='{name}-{item.key}'>"
        f"<input type='{kind}' id='{name}-{item.key}' name='{name}' value='{item.key}'"
        f"{' checked' if checked else ''}{required}{state}>"
        f"<span class='choice-name'>{escape(item.name)}</span>"
        f"<span class='choice-note'>{escape(item.description)}</span>"
        f"<span class='choice-price'><b>₹{grouped(item.price)}</b> {unit}</span></label>"
    )


def _quote_from(values: dict) -> str:
    room = next((room for room in ROOMS if room.key == values.get("room")), None)
    text = values.get("people", "")
    people = int(text) if re.fullmatch(r"[0-9]{1,4}", text) else 0
    if room and 1 <= people <= room.capacity:
        extras = tuple(extra for extra in EXTRAS if extra.key in values.get("extras", []))
        return quote_html(price(room, extras, people))
    return "<p class='quote-empty'>Choose a room and enter the number of people.</p>"


def _prices_json() -> str:
    def plain(item: Item) -> dict:
        return {
            "key": item.key,
            "name": item.name,
            "price": item.price,
            "perPerson": item.per_person,
            "capacity": item.capacity,
        }

    catalogue = {
        "gstPercent": GST_PERCENT,
        "rooms": [plain(room) for room in ROOMS],
        "extras": [plain(extra) for extra in EXTRAS],
    }
    return json.dumps(catalogue).replace("<", "\\u003c")


def _per_person(line: Line) -> str:
    return f" <small>× {_people(line.quantity)}</small>" if line.per_person else ""


def _people(count: int) -> str:
    return "1 person" if count == 1 else f"{count} people"


def _layout(title: str, main: str, name: str = "") -> str:
    """Wrap a page; `name` picks the stylesheet and script that only this page needs."""
    assets = ""
    if name:
        assets = (
            f'<link rel="stylesheet" href="/static/{name}.css">\n'
            f'<script src="/static/{name}.js" defer></script>'
        )
    return _fill("layout.html", {"title": escape(title), "main": main, "assets": assets})


def _fill(name: str, parts: dict[str, str]) -> str:
    return Template((FOLDER / name).read_text(encoding="utf-8")).substitute(parts)
