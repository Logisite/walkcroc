"""PDF extraction: kernel dispatch, fetcher transport, failure softness."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.fetch.extract import extract_document, extract_from_pdf, is_pdf
from walkcroc.kernel.fetch.fetcher import Fetcher


def _minimal_pdf(text: str) -> bytes:
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length "
        + str(len(stream)).encode()
        + b" >>\nstream\n"
        + stream
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


PDF = _minimal_pdf("contact matej@nitroduck.tech now")


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/paper.pdf":
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.end_headers()
            self.wfile.write(PDF)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


def test_extract_from_pdf_finds_email() -> None:
    out = extract_from_pdf(PDF, "nitroduck.tech")
    found = {e.email: e for e in out.emails}
    assert "matej@nitroduck.tech" in found
    assert found["matej@nitroduck.tech"].kind == "personal"
    assert found["matej@nitroduck.tech"].source == "pdf"
    assert "matej@nitroduck.tech" in out.text


def test_is_pdf_by_type_and_magic() -> None:
    assert is_pdf("application/pdf", b"")
    assert is_pdf("", PDF)
    assert not is_pdf("text/html", b"<html></html>")


def test_corrupt_pdf_is_empty_not_an_error() -> None:
    out = extract_from_pdf(b"this is not a pdf", "example.dev")
    assert out.text == ""
    assert out.emails == []
    truncated = extract_from_pdf(PDF[:120], "example.dev")
    assert truncated.emails == []


def test_fetcher_transports_bytes_walk_extracts_once(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    url = f"http://127.0.0.1:{port}/paper.pdf"
    try:
        fetcher = Fetcher(CrawlConfig(out_dir=tmp_path))
        res = fetcher.fetch(url)
        assert res.ok
        assert res.body == PDF
        assert res.text == ""
        walked = extract_document(
            res.content_type, res.body, "nitroduck.tech", base_url=res.final_url
        )
        assert walked.emails_only() == ["matej@nitroduck.tech"]
        assert "matej@nitroduck.tech" in fetcher.fetch_text(url)
    finally:
        srv.shutdown()
