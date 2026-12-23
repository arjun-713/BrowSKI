"""Attached files: local reading, and uploads into real pages without file access."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any, cast

import pytest

pytest.importorskip("browser_use")

from browser_agent.engines.attachments import (
    AttachmentError,
    Attachments,
    ReadAttachmentAction,
)
from browser_agent.engines.evidence import EvidenceLog
from browser_agent.engines.file_upload import accepts
from browser_agent.engines.general_tools import InteractionPolicy, navigation_tools
from browser_agent.engines.lifecycle import ActionApproval

_real_chrome = pytest.mark.skipif(
    os.environ.get("BROWSKI_ENGINE_E2E") != "1", reason="opt-in headless Chrome"
)


def _pdf_with_text(path: Path, pages: list[str]) -> None:
    """A minimal valid PDF; pypdf only needs the page tree, fonts and content streams."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    kids: list[str] = []
    for text in pages:
        lines = " ".join(f"({line}) Tj T*" for line in text.splitlines())
        stream = f"BT /F1 12 Tf 14 TL 40 700 Td {lines} ET".encode()
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
            b"/Resources << /Font << /F1 3 0 R >> >> >>" % len(objects)
        )
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(kids)}] >>".encode()
    output = io.BytesIO()
    output.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(output.tell())
        output.write(b"%d 0 obj\n%s\nendobj\n" % (number, body))
    start = output.tell()
    output.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    output.writelines(b"%010d 00000 n \n" % offset for offset in offsets)
    output.write(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start)
    )
    path.write_bytes(output.getvalue())


async def _read(attachments: Attachments, file: str, part: int = 1) -> Any:
    return await attachments.read(ReadAttachmentAction(file=file, part=part))


async def test_reads_pdf_text_and_keeps_it_as_evidence(tmp_path: Path) -> None:
    invoice = tmp_path / "invoice.pdf"
    _pdf_with_text(invoice, ["Invoice 4711\nTotal due 1,234.50 EUR", "Payment within 14 days"])
    log = EvidenceLog()
    attachments = Attachments((invoice,), log.record_page)
    assert "“invoice.pdf” (application/pdf, 1 KB)" in attachments.briefing()
    part = await _read(attachments, "Invoice.PDF")
    assert "[page 1 of 2]" in part.text and "Total due 1,234.50 EUR" in part.text
    assert "Payment within 14 days" in part.text and part.images == []
    assert "seen on file invoice.pdf" in log.report("The total is 1234.50 EUR.")
    with pytest.raises(AttachmentError, match="has 1 part"):
        await _read(attachments, "invoice.pdf", part=2)
    with pytest.raises(AttachmentError, match="Its files: “invoice.pdf”"):
        await _read(attachments, "/etc/passwd")


async def test_scanned_pdf_and_images_are_shown_to_the_model(tmp_path: Path) -> None:
    from PIL import Image

    Image.new("RGB", (1240, 1754), "white").save(tmp_path / "scan.pdf")
    Image.new("RGBA", (4000, 1000), (255, 0, 0, 0)).save(tmp_path / "photo.png")
    attachments = Attachments(
        (tmp_path / "scan.pdf", tmp_path / "photo.png"), EvidenceLog().record_page
    )
    scan = await _read(attachments, "scan.pdf")
    assert "no text; see the image" in scan.text and len(scan.images) == 1
    photo = await _read(attachments, "photo.png")
    with Image.open(io.BytesIO(photo.images[0].jpeg)) as image:
        assert image.size == (1800, 450)
        # Transparent areas stay readable instead of turning black.
        assert min(cast(tuple[int, ...], image.getpixel((10, 10)))) > 200
    assert set(attachments.viewed) == {"scan page 1.jpg", "photo.png.jpg"}


async def test_reads_documents_and_long_text_in_parts(tmp_path: Path) -> None:
    from docx import Document

    document = Document()
    document.add_paragraph("Curriculum vitae")
    row = document.add_table(rows=1, cols=2).rows[0].cells
    row[0].text, row[1].text = "Name", "Asha"
    document.save(str(tmp_path / "cv.docx"))
    (tmp_path / "rows.csv").write_text("\n".join(f"row {n},{n}" for n in range(6000)))
    (tmp_path / "tool.bin").write_bytes(b"\0\1\2" * 100)
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 nothing here")
    files = tuple(tmp_path / name for name in ("cv.docx", "rows.csv", "tool.bin", "broken.pdf"))
    attachments = Attachments(files, EvidenceLog().record_page)
    assert "Curriculum vitae\nName | Asha" in (await _read(attachments, "cv.docx")).text
    first = await _read(attachments, "rows.csv")
    second = await _read(attachments, "rows.csv", part=2)
    assert "Continue with part 2" in first.text
    last_row = int(first.text.rsplit("row ", 1)[1].split(",")[0])
    assert f"\nrow {last_row + 1},{last_row + 1}\n" in second.text
    for name in ("tool.bin", "broken.pdf"):
        with pytest.raises(AttachmentError, match="can still be uploaded"):
            await _read(attachments, name)


def test_accept_lists() -> None:
    pdf, photo = Path("cv.pdf"), Path("me.JPG")
    assert accepts("", pdf) and accepts(".doc, .PDF", pdf) and accepts("application/pdf", pdf)
    assert accepts("image/*", photo) and accepts(".jpg", photo)
    assert not accepts("image/*", pdf) and not accepts(".doc,.docx", pdf)


_UPLOAD_PAGE = """<title>Apply</title><h1>Apply</h1>
<form><section><h2>Resume</h2><button type=button id=resume>Upload resume</button>
  <input type=file id=cv accept=".pdf" hidden></section>
<section><h2>Photo</h2><label id=photo-label>Upload photo<input type=file id=photo
  accept="image/*" style="display:none"></label></section></form>
<p><input type=file id=kept disabled></p>
<div id=zone><div>Drag and drop your letter here</div></div>
<button id=dynamic>Attach a document</button><button id=nothing>Help</button><ul id=log></ul>
<script>
  const show = input => input.addEventListener('change', async () => {
    for (const file of input.files) {
      const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
      const hash = [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
      document.querySelector('#log').innerHTML +=
        `<li>${input.id}|${file.name}|${file.type}|${file.size}|${hash}</li>`;
    }
    input.value = '';
  });
  document.querySelectorAll('form input[type=file]').forEach(show);
  const zone = document.querySelector('#zone');
  // Like many pages, this one blocks stray drops everywhere.
  document.addEventListener('dragover', event => event.preventDefault());
  zone.addEventListener('drop', event => {
    event.preventDefault();
    const [file] = event.dataTransfer.files;
    document.querySelector('#log').innerHTML += `<li>zone|${file.name}|${file.size}</li>`;
  });
  document.querySelector('#resume').onclick = () => document.querySelector('#cv').click();
  document.querySelector('#dynamic').onclick = () => {
    const input = Object.assign(document.createElement('input'), {type: 'file', id: 'made'});
    show(input);
    input.click();
  };
</script>"""


@_real_chrome
async def test_uploads_the_exact_bytes_only_after_approval(tmp_path: Path) -> None:
    import hashlib
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from browser_agent.engines.browser_use_runtime import ManagedBrowser

    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(_UPLOAD_PAGE)
    # Larger than one piece, with every byte value.
    resume = tmp_path / "Résumé final.pdf"
    resume.write_bytes(bytes(range(256)) * 4100)
    photo = tmp_path / "me.png"
    photo.write_bytes(b"\x89PNG fake")
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(site))
    )
    Thread(target=server.serve_forever, daemon=True).start()
    asked: list[ActionApproval] = []
    answers = [False, True, True, True, True]

    async def approve(request: ActionApproval) -> bool:
        asked.append(request)
        return answers.pop(0)

    policy = InteractionPolicy(
        goal="Apply",
        model_authored=True,
        approve=approve,
        attachments=Attachments((resume, photo), EvidenceLog().record_page),
    )
    tools = cast(Any, navigation_tools(policy))
    try:
        async with ManagedBrowser(highlight_elements=False) as owner:
            browser = cast(Any, owner.browser)
            await browser.start()
            page = await browser.get_current_page()
            await page.goto(f"http://127.0.0.1:{server.server_port}/")

            async def upload(file: str, button: str | None) -> Any:
                state = await browser.get_browser_state_summary(
                    include_screenshot=False, cached=False
                )
                index = next(
                    (
                        i
                        for i, node in state.dom_state.selector_map.items()
                        if node.attributes.get("id") == button
                    ),
                    None,
                )
                assert button is None or index is not None
                params = {"file": file, **({"index": index} if index is not None else {})}
                action = tools.registry.create_action_model().model_validate(
                    {"upload_attachment": params}
                )
                return await tools.act(action, browser)

            async def log() -> list[list[str]]:
                raw = await page.evaluate(
                    "() => JSON.stringify([...document.querySelectorAll('li')]"
                    ".map(e => e.textContent.split('|')))"
                )
                return json.loads(raw)

            declined = await upload(resume.name, "resume")
            assert "declined to upload" in declined.error and await log() == []

            sent = await upload(resume.name, "resume")
            assert sent.error is None, sent.error
            digest = hashlib.sha256(resume.read_bytes()).hexdigest()
            expected = ["cv", resume.name, "application/pdf", "1049600", digest]
            assert await log() == [expected]
            assert asked[0].target == f"{resume.name} to 127.0.0.1"

            wrong = await upload(resume.name, "photo-label")
            assert "only accepts image/*" in wrong.error
            unclear = await upload(photo.name, None)
            assert "several file fields" in unclear.error
            # The field exists only after the click; no file window may open for the user.
            made = await upload(resume.name, "dynamic")
            assert made.error is None, made.error
            assert (await log())[-1] == ["made", *expected[1:]]
            useless = await upload(photo.name, "nothing")
            assert "did not ask for a file" in useless.error
            await page.evaluate("() => { document.querySelector('form').remove(); }")
            # A switched-off field takes nothing, so the user is not even asked.
            questions = len(asked)
            closed = await upload(photo.name, None)
            assert "switched off" in closed.error and len(asked) == questions
            await page.evaluate("() => { document.querySelector('#kept').disabled = false; }")
            assert (await upload(resume.name, None)).error is None
            again = await upload(resume.name, None)
            assert "already holds" in again.extracted_content and len(asked) == questions + 1
            # A page can take files by drag and drop only.
            await page.evaluate("() => { document.querySelector('#kept').remove(); }")
            dropped = await upload(photo.name, None)
            assert dropped.error is None and "drop area" in dropped.extracted_content
            assert (await log())[-1] == ["zone", photo.name, str(photo.stat().st_size)]
            # Every upload is approved; the corrected second resume attempt did not ask again.
            assert [request.target.split(" to ")[0] for request in asked] == [
                resume.name,
                resume.name,
                resume.name,
                photo.name,
                resume.name,
            ]
    finally:
        server.shutdown()
        server.server_close()
