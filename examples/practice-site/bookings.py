"""Rooms, prices, form checks and the booking record for Harbour Shed."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

GST_PERCENT = 18
MAX_DAYS_AHEAD = 730
NOTES_LIMIT = 400


@dataclass(frozen=True)
class Item:
    """Something with a weekly price: a room or an extra."""

    key: str
    name: str
    description: str
    price: int
    per_person: bool = False
    capacity: int = 0


ROOMS = (
    Item(
        "desk",
        "Shared desk",
        "A seat at the long table on the ground floor.",
        2900,
        True,
        12,
    ),
    Item(
        "studio",
        "Window studio",
        "A quiet room facing the harbour, for up to 8.",
        18500,
        False,
        8,
    ),
    Item(
        "hall",
        "Workshop hall",
        "The old boat hall with tall doors, for up to 30.",
        42000,
        False,
        30,
    ),
)
EXTRAS = (
    Item("coffee", "Filter coffee and snacks", "Served at 11 and 4.", 450, True),
    Item("projector", "Projector and screen", "Set up before you arrive.", 1200),
    Item("whiteboard", "Whiteboard and markers", "Two boards on wheels.", 350),
    Item(
        "ferry",
        "Ferry pass from Ernakulam jetty",
        "Both ways, all five days.",
        300,
        True,
    ),
)
HEARD_OPTIONS = (
    "A friend or colleague",
    "Web search",
    "Instagram",
    "Newspaper or magazine",
    "I walked past",
    "Somewhere else",
)
STATES = (
    "Andaman and Nicobar Islands",
    "Andhra Pradesh",
    "Arunachal Pradesh",
    "Assam",
    "Bihar",
    "Chandigarh",
    "Chhattisgarh",
    "Dadra and Nagar Haveli and Daman and Diu",
    "Delhi",
    "Goa",
    "Gujarat",
    "Haryana",
    "Himachal Pradesh",
    "Jammu and Kashmir",
    "Jharkhand",
    "Karnataka",
    "Kerala",
    "Ladakh",
    "Lakshadweep",
    "Madhya Pradesh",
    "Maharashtra",
    "Manipur",
    "Meghalaya",
    "Mizoram",
    "Nagaland",
    "Odisha",
    "Puducherry",
    "Punjab",
    "Rajasthan",
    "Sikkim",
    "Tamil Nadu",
    "Telangana",
    "Tripura",
    "Uttar Pradesh",
    "Uttarakhand",
    "West Bengal",
)

# Text fields in page order: (name, longest accepted value, message when it is empty).
TEXT_FIELDS = (
    ("full_name", 80, "Enter your full name."),
    ("email", 120, "Enter your email address."),
    ("phone", 20, "Enter your phone number."),
    ("company", 80, None),
    ("address", 160, "Enter your address."),
    ("city", 60, "Enter your city or town."),
    ("state", 60, "Choose your state or union territory."),
    ("pin_code", 10, "Enter your PIN code."),
    ("room", 20, "Choose a room."),
    ("start_date", 10, "Choose a start date."),
    ("people", 6, "Enter the number of people."),
    ("heard", 60, "Choose how you heard about us."),
    ("notes", NOTES_LIMIT, None),
    ("terms", 5, "Tick this box to agree to the house rules."),
)
FIELD_ORDER = tuple(name for name, _, _ in TEXT_FIELDS)


@dataclass(frozen=True)
class Line:
    name: str
    quantity: int
    rate: int
    amount: int
    per_person: bool


@dataclass(frozen=True)
class Quote:
    lines: tuple[Line, ...]
    subtotal: int
    gst: int
    total: int


@dataclass(frozen=True)
class Details:
    """A checked booking form."""

    full_name: str
    email: str
    phone: str
    company: str
    address: str
    city: str
    state: str
    pin_code: str
    room: Item
    start_date: date
    people: int
    extras: tuple[Item, ...]
    heard: str
    notes: str


@dataclass(frozen=True)
class Receipt:
    file_name: str
    received_at: datetime


@dataclass
class Booking:
    id: str
    number: str
    issued_at: datetime
    opens_at: float
    details: Details
    quote: Quote
    pdf: bytes = b""
    sha256: str = ""
    receipt: Receipt | None = field(default=None)

    @property
    def pdf_name(self) -> str:
        return f"invoice-{self.number}.pdf"


def local_now() -> datetime:
    return datetime.now().astimezone()


def clean(value: str, multiline: bool = False) -> str:
    """Normalise text and drop control characters; keep line breaks only when allowed."""
    value = unicodedata.normalize("NFC", value).replace("\r\n", "\n").replace("\r", "\n")
    if not multiline:
        value = value.replace("\n", " ")
    kept = (c for c in value if c == "\n" or unicodedata.category(c) not in ("Cc", "Cs"))
    return "".join(kept).strip()


def check_form(form: dict[str, list[str]], today: date) -> tuple[Details | None, dict, dict]:
    """Return (details or None, values to show again, error message by field)."""
    values: dict = {
        name: clean(form.get(name, [""])[0], multiline=name == "notes") for name in FIELD_ORDER
    }
    known_extras = {extra.key for extra in EXTRAS}
    values["extras"] = [key for key in form.get("extras", []) if key in known_extras]

    errors: dict[str, str] = {}
    for name, limit, required in TEXT_FIELDS:
        if not values[name]:
            if required:
                errors[name] = required
        elif len(values[name]) > limit:
            shown = name.replace("_", " ")
            errors[name] = f"Shorten your {shown} to {limit} characters or fewer."

    def check(name: str, passed: object, message: str) -> None:
        if name not in errors and not passed:
            errors[name] = message

    email_ok = re.fullmatch(r"[^\s@,;<>()]+@[^\s@,;<>()]+\.[^\s@,;<>().]{2,}", values["email"])
    check("email", email_ok, "Enter an email address like name@example.com.")
    phone = _phone(values["phone"])
    check("phone", phone, "Enter a 10-digit mobile number, with or without +91.")
    pin_code = values["pin_code"].replace(" ", "")
    pin_ok = re.fullmatch(r"[1-9][0-9]{5}", pin_code)
    check("pin_code", pin_ok, "Enter a 6-digit PIN code, such as 682001.")
    check("state", values["state"] in STATES, "Choose your state or union territory.")
    check("heard", values["heard"] in HEARD_OPTIONS, "Choose how you heard about us.")

    room = next((room for room in ROOMS if room.key == values["room"]), None)
    check("room", room, "Choose a room.")
    start = _date(values["start_date"])
    check("start_date", start, "Choose a start date.")
    if start:
        check("start_date", start >= today, "Choose a start date that has not passed.")
        latest = today + timedelta(days=MAX_DAYS_AHEAD)
        check(
            "start_date",
            start <= latest,
            "Choose a start date within the next two years.",
        )
    people = int(values["people"]) if re.fullmatch(r"[0-9]{1,4}", values["people"]) else 0
    check(
        "people",
        people >= 1,
        "Enter the number of people as a whole number, 1 or more.",
    )
    if room:
        too_many = f"The {room.name.lower()} takes up to {room.capacity} people."
        check("people", people <= room.capacity, too_many)

    if errors or room is None or start is None or phone is None:
        return None, values, errors
    details = Details(
        full_name=values["full_name"],
        email=values["email"],
        phone=phone,
        company=values["company"],
        address=values["address"],
        city=values["city"],
        state=values["state"],
        pin_code=pin_code,
        room=room,
        start_date=start,
        people=people,
        extras=tuple(extra for extra in EXTRAS if extra.key in values["extras"]),
        heard=values["heard"],
        notes=values["notes"],
    )
    return details, values, {}


def price(room: Item, extras: tuple[Item, ...], people: int) -> Quote:
    """Work out the week's price. The page shows the same sum, but this one counts."""
    lines = []
    for item in (room, *extras):
        quantity = people if item.per_person else 1
        lines.append(Line(item.name, quantity, item.price, item.price * quantity, item.per_person))
    subtotal = sum(line.amount for line in lines)
    gst = (subtotal * GST_PERCENT + 50) // 100
    return Quote(tuple(lines), subtotal, gst, subtotal + gst)


def grouped(amount: int) -> str:
    """Indian digit grouping: 131039 becomes 1,31,039."""
    digits = str(amount)
    head, tail = digits[:-3], digits[-3:]
    if not head:
        return tail
    return re.sub(r"(?<=\d)(?=(?:\d\d)+$)", ",", head) + "," + tail


def long_date(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B} {day.year}"


def short_date(day: date) -> str:
    return f"{day.day} {day:%B} {day.year}"


def clock_time(moment: datetime) -> str:
    return f"{moment.hour % 12 or 12}:{moment:%M} {'am' if moment.hour < 12 else 'pm'}"


def _phone(value: str) -> str | None:
    digits = re.sub(r"[\s().-]", "", value)
    match = re.fullmatch(r"(?:\+?91|0)?([6-9][0-9]{9})", digits)
    if not match:
        return None
    number = match.group(1)
    return f"+91 {number[:5]} {number[5:]}"


def _date(value: str) -> date | None:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return None
    try:
        return date(*map(int, value.split("-")))
    except ValueError:
        return None
