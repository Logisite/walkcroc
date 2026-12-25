# 42: On-demand fetch (`walkcroc fetch` + `/api/scrape`)

**What to build:** There is no way to fetch one URL on demand: the CLI has no fetch verb and the API has no scrape endpoint, so getting clean text from a JS-rendered page means driving the browser slice by hand (as was done for pirislabs.io/team). Add an ad-hoc scrape path that reuses what exists: the static path goes through the kernel fetcher + `extract_document` dispatch (ticket 40); the rendered path goes through the browser slice's visit machinery with the ticket-41 settle/scroll layers (`slices/browser_walk`, public surface only). Expose it as `POST /api/scrape` (authenticated like every non-health route) returning `{url, final_url, status, title, text, links, emails}`, and a thin `walkcroc fetch <url>` CLI verb that calls it (text to stdout by default, `--json` for the full payload). One-off execution must not disturb the crawl cycle or the browser queue: bounded by a configurable timeout, counted in the event log, and serialised with fleet work through the existing fleet lock if the fleet path is used.

**Blocked by:** 40, 41

**Status:** done

**Architecture discussion (decisions to record in the PR/commit body):**

1. Execution site: sequential `open_browser` in the daemon process (simple, bounded, contends with nothing) vs dispatching through the fleet's `map_tasks` (shares workers, inherits serialization, but deep-walk records do not carry page text today). Pick one and say why; do not run both.
2. Text surface: `visit_page` returns links/emails/title but not body text. Extend the visit record with text (additive) or scrape via a small slice-level helper in `browser_walk` — either way the daemon API layer must not import slice internals beyond the public surface, and kernel fetch must not learn about browsers.
3. Static-first or browser-first: try HTTP extraction first and fall back to rendering only when the page is thin/empty (the `js_empty_or_thin` signal), mirroring queue logic, rather than rendering everything by default.
4. SSRF posture: a caller-supplied URL is the obvious abuse vector. At minimum refuse link-local/cloud-metadata addresses (169.254.0.0/16, fd00::/8, 127.0.0.0/8 except when the operator explicitly allows private targets in config). Decide the default and record it.
5. Markdown: return clean `text` (innerText / extracted text) for v1; structured markdown conversion is a follow-up, not a blocker.

- [x] `POST /api/scrape` returns status/title/text/links/emails for a static page and for a JS-rendered page
- [x] `walkcroc fetch <url>` prints clean text; `--json` prints the full payload
- [x] Auth required; private/metadata targets refused by default; execution timeout-bounded and logged
- [x] Loopback-fixture tests: static page, lazy JS page (email only after settle/scroll), refused private target
- [x] README API/CLI lists updated; gate (lint, module-size, contract, tests) passes

**Decisions taken:** sequential in-process render bounded by
`scrape_timeout_seconds` (fleet records carry no page text, and
one-off scrapes must not disturb the crawl queue); static-first via
the fetcher/extract dispatch, rendered fallback only on the thin
signal; `visit_page` gained additive `capture_text` and a public
`scrape_page` in the browser slice. SSRF: scheme allowlist,
resolved-IP checks before fetch and after redirects, final URL
rechecked after render; link-local/metadata always refused, private
only via `scrape_allow_private`. Clean text only for v1; markdown
conversion deferred.
