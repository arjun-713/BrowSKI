"""A small PDF writer for one-page invoices, using only the standard library.

The text stays selectable, and the same booking always gives the same bytes.
"""

from __future__ import annotations

import unicodedata

from bookings import GST_PERCENT, Booking, grouped, long_date, short_date

PAGE_WIDTH, PAGE_HEIGHT = 595, 842
LEFT, RIGHT = 48, PAGE_WIDTH - 48

Color = tuple[float, float, float]

SEA = (0.047, 0.357, 0.38)
INK = (0.07, 0.16, 0.18)
MUTED = (0.29, 0.38, 0.4)
RULE = (0.77, 0.84, 0.83)
WHITE = (1, 1, 1)
FOAM = (0.86, 0.93, 0.92)

# Advance widths of Helvetica and Helvetica-Bold for cp1252 characters 32 to 255.
_REGULAR = """
278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556
556 556 278 278 584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778
667 778 722 667 611 722 667 944 667 667 611 278 278 278 469 556 333 556 556 500 556 556 278 556
556 222 222 500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 260 334 584 350
556 350 222 556 333 1000 556 556 333 1000 667 333 1000 350 611 350 350 222 222 333 333 350 556
1000 333 1000 500 333 944 350 500 667 278 333 556 556 556 556 260 556 333 737 370 556 584 333 737
333 400 584 333 333 333 556 537 278 333 333 365 556 834 834 834 611 667 667 667 667 667 667 1000
722 667 667 667 667 278 278 278 278 722 722 778 778 778 778 778 584 778 722 722 722 722 667 667
611 556 556 556 556 556 556 889 500 556 556 556 556 278 278 278 278 556 556 556 556 556 556 556
584 611 556 556 556 556 500 556 500
"""
_BOLD = """
278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556
556 556 333 333 584 584 584 611 975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778
667 778 722 667 611 722 667 944 667 667 611 333 278 333 584 556 333 556 611 556 611 556 333 611
611 278 278 556 278 889 611 611 611 611 389 556 333 611 556 778 556 556 500 389 280 389 584 350
556 350 278 556 500 1000 556 556 333 1000 667 333 1000 350 611 350 350 278 278 500 500 350 556
1000 333 1000 556 333 944 350 500 667 278 333 556 556 556 556 280 556 333 737 370 556 584 333 737
333 400 584 333 333 333 611 556 278 333 333 365 556 834 834 834 611 722 722 722 722 722 722 1000
722 667 667 667 667 278 278 278 278 722 722 778 778 778 778 778 584 778 722 722 722 722 667 667
611 556 556 556 556 556 556 889 556 556 556 556 556 278 278 278 278 611 611 611 611 611 611 611
584 611 611 611 611 611 556 611 556
"""
WIDTHS = {
    False: tuple(int(width) for width in _REGULAR.split()),
    True: tuple(int(width) for width in _BOLD.split()),
}


def encode(text: str) -> bytes:
    """Encode for the built-in fonts, which know cp1252 only (so no rupee sign)."""
    out = bytearray()
    for char in unicodedata.normalize("NFC", text).replace("\u20b9", "Rs. "):
        if ord(char) < 32:
            out += b" "
            continue
        try:
            out += char.encode("cp1252")
        except UnicodeEncodeError:
            plain = unicodedata.normalize("NFKD", char).encode("ascii", "ignore")
            out += plain or b"?"
    return bytes(out)


def text_width(text: str, size: float, bold: bool = False) -> float:
    widths = WIDTHS[bold]
    return sum(widths[code - 32] for code in encode(text)) * size / 1000


def wrap(text: str, width: float, size: float, bold: bool = False, most: int = 3) -> list[str]:
    """Break text into at most `most` lines; long words are split, the rest is trimmed."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            while word:
                joined = f"{line} {word}" if line else word
                if text_width(joined, size, bold) <= width:
                    line, word = joined, ""
                elif line:
                    lines.append(line)
                    line = ""
                else:
                    cut = len(word) - 1
                    while cut > 1 and text_width(word[:cut], size, bold) > width:
                        cut -= 1
                    lines.append(word[:cut])
                    word = word[cut:]
        if line:
            lines.append(line)
    if len(lines) > most:
        last = lines[most - 1]
        while last and text_width(last + "...", size, bold) > width:
            last = last[:-1]
        lines = [*lines[: most - 1], last.rstrip() + "..."]
    return lines


class Page:
    """Collects drawing commands. Here y is measured from the top of the page."""

    def __init__(self) -> None:
        self.commands: list[bytes] = []

    def fill(self, x: float, y: float, width: float, height: float, color: Color) -> None:
        box = f"{x:.2f} {PAGE_HEIGHT - y - height:.2f} {width:.2f} {height:.2f} re f"
        self.commands.append(f"{_rgb(color)} rg {box}".encode("ascii"))

    def rule(self, y: float, x: float = LEFT, color: Color = RULE) -> None:
        self.fill(x, y, RIGHT - x, 0.8, color)

    def text(
        self,
        x: float,
        y: float,
        text: str,
        size: float = 10,
        bold: bool = False,
        color: Color = INK,
        right: bool = False,
    ) -> None:
        if right:
            x -= text_width(text, size, bold)
        raw = encode(text).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        font = "F2" if bold else "F1"
        start = f"BT {_rgb(color)} rg /{font} {size} Tf {x:.2f} {PAGE_HEIGHT - y:.2f} Td ("
        self.commands.append(start.encode("ascii") + raw + b") Tj ET")

    def block(
        self, x: float, y: float, lines: list[str], size: float = 10, bold: bool = False
    ) -> float:
        for line in lines:
            self.text(x, y, line, size, bold)
            y += size * 1.45
        return y


def render_invoice(booking: Booking) -> bytes:
    details, quote = booking.details, booking.quote
    page = Page()

    page.fill(0, 0, PAGE_WIDTH, 98, SEA)
    page.text(LEFT, 50, "Harbour Shed", 24, bold=True, color=WHITE)
    page.text(
        LEFT,
        70,
        "Workrooms by the week. Old Boat Jetty, Fort Kochi, Kerala",
        9.5,
        color=FOAM,
    )
    page.text(RIGHT, 50, "Invoice", 24, bold=True, color=WHITE, right=True)
    page.text(RIGHT, 70, booking.number, 11, color=FOAM, right=True)

    middle = 312
    for x, label, value in (
        (LEFT, "Invoice number", booking.number),
        (180, "Issued", short_date(booking.issued_at.date())),
        (middle, "Booking starts", long_date(details.start_date)),
    ):
        page.text(x, 132, label, 9, color=MUTED)
        page.text(x, 148, value, 11, bold=True)
    page.rule(168)

    column = middle - LEFT - 24
    page.text(LEFT, 194, "Billed to", 9, color=MUTED)
    y = page.block(LEFT, 211, wrap(details.full_name, column, 11, True, 2), 11, bold=True)
    place = f"{details.city}, {details.state} {details.pin_code}"
    for text, most in (
        (details.company, 2),
        (details.address, 3),
        (place, 2),
        (details.email, 2),
        (details.phone, 1),
    ):
        y = page.block(LEFT, y, wrap(text, column, 10, most=most))

    people = "1 person" if details.people == 1 else f"{details.people} people"
    page.text(middle, 194, "Booking", 9, color=MUTED)
    page.text(middle, 211, details.room.name, 11, bold=True)
    page.block(middle, 227, ["Five working days from the start date", people])

    y += 22
    rate_x, quantity_x = 385, 452
    page.fill(LEFT, y, RIGHT - LEFT, 24, FOAM)
    page.text(LEFT + 10, y + 16, "Item", 9, bold=True)
    page.text(rate_x, y + 16, "Rate (INR)", 9, bold=True, right=True)
    page.text(quantity_x, y + 16, "Quantity", 9, bold=True, right=True)
    page.text(RIGHT - 10, y + 16, "Amount (INR)", 9, bold=True, right=True)
    y += 24
    for line in quote.lines:
        name = f"{line.name}, per person" if line.per_person else line.name
        page.text(LEFT + 10, y + 16, name)
        page.text(rate_x, y + 16, grouped(line.rate), right=True)
        page.text(quantity_x, y + 16, str(line.quantity), right=True)
        page.text(RIGHT - 10, y + 16, grouped(line.amount), right=True)
        y += 24
        page.rule(y)

    y += 24
    for label, amount in (
        ("Subtotal", quote.subtotal),
        (f"GST {GST_PERCENT}%", quote.gst),
    ):
        page.text(middle, y, label, color=MUTED)
        page.text(RIGHT - 10, y, grouped(amount), right=True)
        y += 18
    page.rule(y - 8, middle, INK)
    page.text(middle, y + 12, "Total", 13, bold=True)
    page.text(RIGHT - 10, y + 12, f"INR {grouped(quote.total)}", 13, bold=True, right=True)
    y += 46

    if details.notes:
        page.text(LEFT, y, "Your notes", 9, color=MUTED)
        page.block(LEFT, y + 16, wrap(details.notes, RIGHT - LEFT, 10, most=7))

    page.rule(786)
    note = "Practice invoice from a practice website. Not a tax document, no payment is due."
    page.text(LEFT, 803, note, 8.5, color=MUTED)
    return _document(page, booking)


def _document(page: Page, booking: Booking) -> bytes:
    stream = b"\n".join(page.commands)
    fonts = "/Type /Font /Subtype /Type1 /Encoding /WinAnsiEncoding /BaseFont"
    created = f"{booking.issued_at:%Y%m%d%H%M%S}"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /Lang (en-IN) >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
            "/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>"
        ).encode("ascii"),
        f"<< {fonts} /Helvetica >>".encode("ascii"),
        f"<< {fonts} /Helvetica-Bold >>".encode("ascii"),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        (
            f"<< /Title (Invoice {booking.number}) /Author (Harbour Shed) "
            f"/CreationDate (D:{created}) >>"
        ).encode("ascii"),
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info 7 0 R >>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def _rgb(color: Color) -> str:
    return " ".join(f"{part:.3f}" for part in color)
