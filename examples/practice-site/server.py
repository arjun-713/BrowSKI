"""Harbour Shed: a small practice booking site. Run it with `python3 server.py`.

Everything stays in memory on this computer; stopping the server forgets all bookings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pages
from bookings import (
    Booking,
    Details,
    Receipt,
    check_form,
    clean,
    local_now,
    price,
)
from invoice_pdf import render_invoice

HOST = "127.0.0.1"
DEFAULT_PORT = 4173
DEFAULT_DELAY = 120
MAX_FORM = 64 * 1024
MAX_PDF = 10 * 1024 * 1024
MAX_UPLOAD = MAX_PDF + 64 * 1024  # room for the multipart headers around the file
MAX_DISCARD = 100 * 1024 * 1024

STATIC = Path(__file__).resolve().parent / "static"
STATIC_TYPES = {
    "style.css": "text/css; charset=utf-8",
    "form.css": "text/css; charset=utf-8",
    "booking.css": "text/css; charset=utf-8",
    "form.js": "text/javascript; charset=utf-8",
    "booking.js": "text/javascript; charset=utf-8",
    "icon.svg": "image/svg+xml",
}
BOOKING_PATH = re.compile(r"/bookings/([0-9a-f]{16})(/invoice\.pdf|/status)?")


class RequestError(Exception):
    """A request we refuse, with a status and a sentence for the visitor."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class Office:
    """Keeps the bookings and decides whether a returned invoice is the right one."""

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self._bookings: dict[str, Booking] = {}
        self._lock = threading.Lock()

    def find(self, booking_id: str) -> Booking | None:
        with self._lock:
            return self._bookings.get(booking_id)

    def book(self, details: Details) -> Booking:
        issued_at = local_now().replace(microsecond=0)
        with self._lock:
            number = f"HS-{issued_at.year}-{len(self._bookings) + 1:04d}"
            booking = Booking(
                id=secrets.token_hex(8),
                number=number,
                issued_at=issued_at,
                opens_at=time.time() + self.delay,
                details=details,
                quote=price(details.room, details.extras, details.people),
            )
            booking.pdf = render_invoice(booking)
            booking.sha256 = hashlib.sha256(booking.pdf).hexdigest()
            self._bookings[booking.id] = booking
        return booking

    def receive(self, booking: Booking, files: list[tuple[str, bytes]]) -> None:
        """Accept the invoice, or raise RequestError with the reason."""
        with self._lock:
            if booking.receipt:
                return
            left = booking.opens_at - time.time()
            if left > 0:
                wait = pages.countdown(left)
                raise RequestError(
                    HTTPStatus.FORBIDDEN,
                    f"The upload is not open yet. It opens in {wait}.",
                )
            files = [(name, data) for name, data in files if name or data]
            if not files:
                raise RequestError(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    "Choose your invoice PDF, then upload it.",
                )
            if len(files) > 1:
                raise RequestError(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    "Upload one file: your invoice PDF.",
                )
            name, data = files[0]
            if len(data) > MAX_PDF:
                raise too_large()
            if not data.startswith(b"%PDF-"):
                raise RequestError(
                    HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    f"{name} is not a PDF. Upload the PDF you downloaded from this page.",
                )
            if hashlib.sha256(data).hexdigest() != booking.sha256:
                raise RequestError(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    "This is not the invoice we issued for this booking. "
                    f"Look for {booking.pdf_name} and try again.",
                )
            booking.receipt = Receipt(name, local_now())


def too_large() -> RequestError:
    return RequestError(
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
        "That file is larger than 10 MB. Choose a smaller PDF.",
    )


def read_multipart(body: bytes, content_type: str, field: str) -> list[tuple[str, bytes]]:
    """Return (file name, exact bytes) for each file sent in `field`."""
    match = re.search(r'boundary="?([^";]{1,200})"?', content_type)
    if not content_type.lower().startswith("multipart/form-data") or not match:
        raise RequestError(HTTPStatus.BAD_REQUEST, "Send the file with the form on this page.")
    files = []
    delimiter = b"\r\n--" + match.group(1).encode("latin-1")
    for part in (b"\r\n" + body).split(delimiter)[1:-1]:
        head, found, data = part.partition(b"\r\n\r\n")
        if not found:
            continue
        headers = head.decode("utf-8", "replace")
        name = re.search(r'[; ]name="([^"]*)"', headers)
        file_name = re.search(r'filename="([^"]*)"', headers)
        if name and name.group(1) == field and file_name:
            shown = clean(re.split(r"[\\/]", file_name.group(1).replace("%22", '"'))[-1])
            files.append((shown[:120], data))
    return files


class Handler(BaseHTTPRequestHandler):
    server_version = "HarbourShed/1.0"
    timeout = 30
    office: Office

    def do_GET(self) -> None:
        self._answer(self._get)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        self._answer(self._post)

    def _answer(self, action: Callable[[str], None]) -> None:
        try:
            action(urlsplit(self.path).path)
        except RequestError as error:
            missing = error.status == HTTPStatus.NOT_FOUND
            title = "Page not found" if missing else "That did not work"
            page = pages.message_page(title, error.message)
            self._send(page, status=error.status)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _get(self, path: str) -> None:
        if path == "/":
            self._send(pages.form_page({}, {}, local_now().date()))
            return
        static_name = path[len("/static/") :] if path.startswith("/static/") else ""
        if static_name in STATIC_TYPES:
            data = (STATIC / static_name).read_bytes()
            self._send(data, STATIC_TYPES[static_name], cache="no-cache")
            return
        booking, action = self._booking(path)
        if action == "/invoice.pdf":
            disposition = f'attachment; filename="{booking.pdf_name}"'
            self._send(booking.pdf, "application/pdf", {"Content-Disposition": disposition})
        elif action == "/status":
            left = max(0.0, booking.opens_at - time.time())
            status = {
                "open": left <= 0,
                "opensInMs": math.ceil(left * 1000),
                "received": booking.receipt is not None,
            }
            self._send(json.dumps(status), "application/json")
        else:
            self._send(pages.booking_page(booking, time.time(), self.office.delay))

    def _post(self, path: str) -> None:
        if path == "/":
            self._create_booking()
            return
        # Read the whole body before refusing anything: a browser that is cut off halfway
        # through an upload shows a connection error instead of our message.
        body, refusal = b"", None
        try:
            body = self._read_body(MAX_UPLOAD, too_large())
        except RequestError as error:
            refusal = error
        booking, action = self._booking(path)
        if action:
            raise RequestError(HTTPStatus.METHOD_NOT_ALLOWED, "This address only shows a page.")
        try:
            if refusal:
                raise refusal
            files = read_multipart(body, self.headers.get("Content-Type", ""), "invoice")
            self.office.receive(booking, files)
        except RequestError as error:
            page = pages.booking_page(booking, time.time(), self.office.delay, error.message)
            self._send(page, status=error.status)
            return
        self._redirect(f"/bookings/{booking.id}#return-invoice")

    def _create_booking(self) -> None:
        too_long = RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "The form is too long.")
        body = self._read_body(MAX_FORM, too_long)
        try:
            text = body.decode("utf-8")
            form = parse_qs(text, keep_blank_values=True, max_num_fields=60)
        except ValueError:
            message = "We could not read the form. Go back and send it again."
            raise RequestError(HTTPStatus.BAD_REQUEST, message) from None
        today = local_now().date()
        details, values, errors = check_form(form, today)
        if details is None:
            page = pages.form_page(values, errors, today)
            self._send(page, status=HTTPStatus.UNPROCESSABLE_ENTITY)
            return
        self._redirect(f"/bookings/{self.office.book(details).id}")

    def _booking(self, path: str) -> tuple[Booking, str]:
        match = BOOKING_PATH.fullmatch(path)
        booking = self.office.find(match.group(1)) if match else None
        if match and booking:
            return booking, match.group(2) or ""
        raise RequestError(
            HTTPStatus.NOT_FOUND,
            "Check the address. Bookings are forgotten when the site is restarted.",
        )

    def _read_body(self, limit: int, too_long: RequestError) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            raise RequestError(HTTPStatus.LENGTH_REQUIRED, "The request has no length.")
        if length <= limit:
            return self.rfile.read(length)
        left = min(length, MAX_DISCARD)
        while left > 0:
            chunk = self.rfile.read(min(left, 64 * 1024))
            if not chunk:
                break
            left -= len(chunk)
        raise too_long

    def _redirect(self, location: str) -> None:
        self._send("", status=HTTPStatus.SEE_OTHER, extra={"Location": location})

    def _send(
        self,
        body: str | bytes,
        content_type: str = "text/html; charset=utf-8",
        extra: dict[str, str] | None = None,
        status: HTTPStatus = HTTPStatus.OK,
        cache: str = "no-store",
    ) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)


class Server(ThreadingHTTPServer):
    daemon_threads = True


def make_server(port: int = DEFAULT_PORT, delay: float = DEFAULT_DELAY) -> Server:
    handler = type("OfficeHandler", (Handler,), {"office": Office(delay)})
    return Server((HOST, port), handler)


def port_in_use(port: int) -> bool:
    """Ask instead of only binding: macOS can let two programs share one port."""
    try:
        with socket.create_connection(("localhost", port), timeout=0.5):
            return True
    except OSError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Harbour Shed, a practice booking site.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="default: %(default)s")
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY,
        help="seconds until the invoice upload opens (default: %(default)s)",
    )
    options = parser.parse_args()
    if not 1 <= options.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if not 0 <= options.delay <= 86400:
        parser.error("--delay must be between 0 and 86400 seconds")

    busy = f"Port {options.port} is already in use. Stop that program or choose another --port."
    if port_in_use(options.port):
        print(busy, file=sys.stderr)
        return 1
    try:
        server = make_server(options.port, options.delay)
    except OSError as error:
        print(f"{busy} ({error.strerror})", file=sys.stderr)
        return 1
    print(f"Harbour Shed is open at http://localhost:{options.port}", flush=True)
    print(
        f"Invoice uploads open {options.delay:g} seconds after each booking.",
        flush=True,
    )
    print("Press Control-C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
