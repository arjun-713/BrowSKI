"""Checks for the practice site: python3 -m unittest examples/practice-site/test_site.py"""

from __future__ import annotations

import http.client
import json
import re
import socket
import subprocess
import sys
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))

import invoice_pdf
import server
from bookings import Booking, grouped, local_now

HERE = Path(__file__).resolve().parent
DELAY = 60
TODAY = local_now().date()
START = (TODAY + timedelta(days=30)).isoformat()
FORM = {
    "full_name": "Ananya Rao",
    "email": "ananya.rao@example.com",
    "phone": "098450-00000",
    "company": "Paper Kite Design",
    "address": "Flat 3B, Lotus House, 14 Lake Road",
    "city": "Mysuru",
    "state": "Karnataka",
    "pin_code": "570 001",
    "room": "studio",
    "start_date": START,
    "people": "6",
    "extras": ["coffee", "projector"],
    "heard": "A friend or colleague",
    "notes": "We arrive around 9:30.",
    "terms": "yes",
}


class SiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.site = server.make_server(port=0, delay=DELAY)
        cls.port = cls.site.server_address[1]
        cls.thread = threading.Thread(target=cls.site.serve_forever, args=(0.05,))
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.site.shutdown()
        cls.site.server_close()
        cls.thread.join()

    def request(self, method, path, body=None, content_type=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": content_type} if content_type else {}
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, data

    def send_form(self, **changes):
        body = urlencode({**FORM, **changes}, doseq=True)
        return self.request("POST", "/", body, "application/x-www-form-urlencoded")

    def book(self, **changes) -> str:
        response, _ = self.send_form(**changes)
        self.assertEqual(response.status, 303)
        path = response.getheader("Location")
        self.assertRegex(path, r"^/bookings/[0-9a-f]{16}$")
        return path

    def upload(self, path, data, name="invoice.pdf", content_type="application/pdf"):
        mark = "----practice-site-test"
        head = (
            f'--{mark}\r\nContent-Disposition: form-data; name="invoice"; filename="{name}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        )
        body = head.encode() + data + f"\r\n--{mark}--\r\n".encode()
        response, page = self.request("POST", path, body, f"multipart/form-data; boundary={mark}")
        return response, page.decode()

    def test_booking_shows_the_details_and_the_server_price(self) -> None:
        path = self.book()
        response, page = self.request("GET", path)
        page = page.decode()
        self.assertEqual(response.status, 200)
        self.assertRegex(page, r"Invoice HS-\d{4}-\d{4}")
        for text in (
            "Ananya Rao",
            "ananya.rao@example.com",
            "+91 98450 00000",
            "Mysuru, Karnataka 570001",
            "Window studio, 6 people",
            "₹22,400",
            "₹4,032",
            "₹26,432",
            "Opens in",
        ):
            self.assertIn(text, page)

    def test_errors_sit_next_to_fields_and_values_are_kept(self) -> None:
        response, page = self.send_form(
            email="not-an-email",
            phone="12345",
            pin_code="12",
            people="9",
            terms="",
            room="studio",
        )
        page = page.decode()
        self.assertEqual(response.status, 422)
        for name in ("email", "phone", "pin_code", "people", "terms"):
            self.assertIn(f"id='{name}-error'", page)
        self.assertNotIn("id='full_name-error'", page)
        self.assertIn("The window studio takes up to 8 people.", page)
        self.assertIn('value="Ananya Rao"', page)
        self.assertIn('value="not-an-email"', page)
        self.assertIn("<option selected>Karnataka</option>", page)
        self.assertRegex(page, r"value='studio' checked")
        self.assertRegex(page, r"value='coffee' checked")

    def test_empty_past_and_odd_values_are_refused(self) -> None:
        response, page = self.request("POST", "/", "", "application/x-www-form-urlencoded")
        self.assertEqual(response.status, 422)
        self.assertEqual(page.decode().count("class='error'"), 12)
        for changes in (
            {"start_date": (TODAY - timedelta(days=1)).isoformat()},
            {"start_date": "2027-02-31"},
            {"state": "Atlantis"},
            {"room": "attic"},
            {"people": "0"},
            {"people": "9" * 5000},
            {"notes": "x" * 401},
        ):
            with self.subTest(changes=str(changes)[:40]):
                self.assertEqual(self.send_form(**changes)[0].status, 422)

    def test_visitor_text_is_escaped(self) -> None:
        attack = "<script>alert('x')</script> \"& $total"
        _, page = self.send_form(full_name=attack, email="bad")
        self.assertNotIn(b"<script>alert", page)
        path = self.book(full_name=attack, notes=attack, company=attack)
        _, page = self.request("GET", path)
        self.assertNotIn(b"<script>alert", page)
        self.assertIn("&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;", page.decode())
        self.assertIn("$total", page.decode())

    def test_pdf_is_well_formed_and_always_the_same(self) -> None:
        path = self.book(full_name="Ananya (Anu) Rao")
        response, pdf = self.request("GET", f"{path}/invoice.pdf")
        number = re.search(r"HS-\d{4}-\d{4}", response.getheader("Content-Disposition")).group()
        self.assertEqual(response.getheader("Content-Type"), "application/pdf")
        self.assertEqual(
            response.getheader("Content-Disposition"),
            f'attachment; filename="invoice-{number}.pdf"',
        )
        self.check_structure(pdf)
        for text in (number, r"Ananya \(Anu\) Rao", "Window studio", "INR 26,432"):
            self.assertIn(f"({text}) Tj".encode(), pdf)
        self.assertEqual(self.request("GET", f"{path}/invoice.pdf")[1], pdf)
        self.assertEqual(invoice_pdf.render_invoice(self.booking(path)), pdf)

    def test_pdf_copes_with_other_scripts_and_long_text(self) -> None:
        path = self.book(
            full_name="ಅನನ್ಯ Ān José " + "W" * 60,
            company="W" * 80,
            address="W" * 160,
            city="W" * 60,
            email="w" * 100 + "@example.com",
            notes="₹500 for tea?\n" + "long words " * 34,
            room="hall",
            extras=["coffee", "projector", "whiteboard", "ferry"],
        )
        _, pdf = self.request("GET", f"{path}/invoice.pdf")
        self.check_structure(pdf)
        self.assertIn(b"Rs. 500 for tea?", pdf)
        self.assertIn(b"...) Tj", pdf)
        heights = [float(y) for y in re.findall(rb" ([\d.-]+) Td \(", pdf)]
        # Everything above the footer note stays above it.
        self.assertGreater(min(y for y in heights if y != 842 - 803), 842 - 786)

    def check_structure(self, pdf: bytes) -> None:
        self.assertTrue(pdf.startswith(b"%PDF-1.4\n"))
        self.assertTrue(pdf.endswith(b"%%EOF\n"))
        xref = int(re.search(rb"startxref\n(\d+)\n", pdf).group(1))
        self.assertTrue(pdf[xref:].startswith(b"xref\n0 8\n"))
        entries = re.findall(rb"(\d{10}) \d{5} ([nf]) \n", pdf[xref:])
        self.assertEqual(len(entries), 8)
        for number, (offset, kind) in enumerate(entries):
            if kind == b"n":
                self.assertTrue(pdf[int(offset) :].startswith(b"%d 0 obj\n" % number))
        stream = re.search(rb"/Length (\d+) >>\nstream\n(.*)\nendstream", pdf, re.DOTALL)
        self.assertEqual(int(stream.group(1)), len(stream.group(2)))

    def test_upload_waits_then_accepts_only_the_issued_invoice(self) -> None:
        path = self.book()
        _, pdf = self.request("GET", f"{path}/invoice.pdf")
        other = self.request("GET", f"{self.book()}/invoice.pdf")[1]

        waiting = self.status(path)
        self.assertFalse(waiting["open"])
        self.assertTrue(0 < waiting["opensInMs"] <= DELAY * 1000)
        response, page = self.upload(path, pdf)
        self.assertEqual(response.status, 403)
        self.assertIn("The upload is not open yet.", page)

        # Move the opening time instead of sleeping, so a busy computer cannot fail this.
        self.booking(path).opens_at = time.time()
        self.assertTrue(self.status(path)["open"])
        cases = (
            (
                other,
                "invoice.pdf",
                422,
                "This is not the invoice we issued for this booking.",
            ),
            (pdf + b"\n", "invoice.pdf", 422, "This is not the invoice we issued"),
            (b"hello", "<b>.txt", 415, "&lt;b&gt;.txt is not a PDF."),
            (b"", "", 422, "Choose your invoice PDF"),
            (b"%PDF-" + b"0" * server.MAX_PDF, "big.pdf", 413, "larger than 10 MB"),
            (b"%PDF-" + b"0" * server.MAX_UPLOAD, "huge.pdf", 413, "larger than 10 MB"),
        )
        for data, name, status, message in cases:
            with self.subTest(name=name, status=status):
                response, page = self.upload(path, data, name)
                self.assertEqual(response.status, status)
                self.assertIn(message, page)
                self.assertNotIn("Invoice received", page)

        response, _ = self.upload(path, pdf, "my copy.pdf")
        self.assertEqual(response.status, 303)
        for _ in range(2):  # and again after a reload
            page = self.request("GET", path)[1].decode()
            self.assertIn("Invoice received", page)
            self.assertIn("my copy.pdf", page)
        self.assertTrue(self.status(path)["received"])

    def booking(self, path: str) -> Booking:
        return self.site.RequestHandlerClass.office.find(path.rsplit("/", 1)[1])

    def status(self, path: str) -> dict:
        return json.loads(self.request("GET", f"{path}/status")[1])

    def test_unknown_addresses_are_not_found(self) -> None:
        for path in (
            "/bookings/0123456789abcdef",
            "/static/../server.py",
            "/static/x",
            "/nope",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path)[0].status, 404)

    def test_a_used_port_gives_a_clear_message(self) -> None:
        result = subprocess.run(
            [sys.executable, "-B", str(HERE / "server.py"), "--port", str(self.port)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"Port {self.port} is already in use.", result.stderr)

    def test_the_site_listens_on_this_computer_only(self) -> None:
        self.assertEqual(self.site.socket.getsockname()[0], "127.0.0.1")
        self.assertEqual(self.site.socket.family, socket.AF_INET)

    def test_rupees_use_indian_grouping(self) -> None:
        shown = [grouped(amount) for amount in (0, 350, 2900, 26432, 131039, 12345678)]
        self.assertEqual(shown, ["0", "350", "2,900", "26,432", "1,31,039", "1,23,45,678"])


if __name__ == "__main__":
    unittest.main()
