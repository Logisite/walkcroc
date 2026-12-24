# 40: PDF text extraction in the kernel fetcher

**What to build:** PDFs are silently useless today: the fetcher decodes every body as UTF-8 text, so a PDF becomes garbage and any emails inside whitepapers or papers are missed. Add PDF handling to the kernel fetch layer: the fetcher detects PDFs by content type (with `%PDF-` magic as fallback), extracts their text, and returns it through the same `PageExtraction` shape the HTML path returns, so http_walk deposits and links work unchanged. Classifying and depositing stays exactly where it is (kernel scheduling); this is a format concern inside `kernel/fetch/`, not a new slice. The extractor is `pdf-oxide`: a Rust crate with Python bindings
(MIT OR Apache-2.0), adopted per the standing pro-library/pro-crate
preference with Python as glue. Verified on this host:
`PdfDocument.from_bytes(body).extract_text(page)` extracts text from
raw fetcher bytes with no temp files. It claims a 0.8 ms median per
document on its 3,830-file corpus, roughly 5x the native leaders and
far ahead of pure-Python `pypdf`; PyMuPDF was rejected on its AGPL
licence despite comparable speed. The wheel is ~26 MB of native code,
so it is lazy-imported on first PDF, like the rest of ticket 39.

**Blocked by:** none

**Status:** done

**Architecture discussion (resolve before implementing):**

1. Fetcher API shape: `FetchResult.text` is a decoded `str`, and `fetch_text` callers expect text. Option A: extract inside the fetcher and hand back text (smallest change, keeps one return shape). Option B: carry raw bytes on `FetchResult` and let the extract layer branch on mime type (cleaner long-term, touches every fetcher consumer). Prefer A unless a second binary format is already queued.
2. Module placement: grow `kernel/fetch/extract.py` or split `kernel/fetch/pdf.py`? Check the 400-line gate first; `extract.py` is already large from cf-email deobfuscation and harvesters.
3. Reachability: does `is_asset_url` in kernel scheduling currently refuse `.pdf` links, so seeded PDF links never reach the fetcher? Verify before writing extraction code; the fix may include an allowlist exception for PDFs in the walk, decided here, not in the slice.
4. Failure semantics: encrypted PDFs, truncated bodies at `max_bytes`, and scanned/image-only PDFs (no text layer) must fail soft — recorded, not retried forever, and never deposited as garbage text. OCR is explicitly out of scope. `pdf-oxide` distinguishes parse, permission and authentication errors; map them onto the failure taxonomy instead of leaking exception types.
5. Dependency weight: the native wheel is ~26 MB. Accept it consciously (lazy import keeps it off the startup path), and re-check `uv lock` size impact at implementation time; if it grows unreasonably, fall back to `pypdf` rather than hand-rolling.
5. Provenance: deposits from PDFs carry the PDF URL as source, same as HTML. Links inside PDFs are out of scope for v1.

- [x] Fetcher returns extracted text for `application/pdf` responses; HTML behaviour byte-identical
- [x] Fixture PDF on a loopback server yields its email with provenance through the http walk
- [x] `.pdf` links encountered during a walk are visited (or an explicit decision says otherwise)
- [x] Encrypted/truncated/image-only PDFs fail soft and are recorded
- [x] `pdf-oxide` declared via uv and locked, lazy-imported on first PDF; module-size and contract gates pass

**Decisions taken:** fetcher API is option B (raw `body` bytes on `FetchResult`, single extraction site at the
`extract_document` dispatch; the fetcher no longer decodes or extracts PDFs a second time, and
`fetch_text` routes through the same dispatch). Extraction is split by behaviour into the
`kernel/fetch/extract/` package (`emails`, `html`, `pdf`), replacing the former god module.
PDF links already enqueue in http_walk (it never filtered assets); `pdf` stays in
`ASSET_EXTS` so the browser queue never tries to render one. `pdf_max_pages` is configurable
(default 50) in the crawl section. Shipped default-on as a behaviour fix.
