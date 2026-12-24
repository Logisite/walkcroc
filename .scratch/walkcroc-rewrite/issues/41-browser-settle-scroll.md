# 41: Browser settle-and-scroll before harvest in browser_walk

**What to build:** Browser visits currently load with `domcontentloaded`, sleep a fixed 1200 ms, do a short random "humanise" scroll, then harvest emails and links. Pages that render late (SPAs, lazy content below the fold) can be harvested before their content exists — the pirislabs/nitroduck class of miss. Replace the fixed sleep with a settle condition and scroll the page to the bottom until its height stabilises before harvesting, both through the page protocol in `slices/browser_walk/render.py` and exercised in `visit.py:visit_page`. This is a sub-behaviour of the browser slice: kernel learns nothing about selectors or scrolling, launch options stay in `pool.py`, and the knobs (wait budget, scroll budget) live in `CrawlConfig` and arrive via `ctx`, exactly like `block_webgl` and `browser_batch_pages` did.

**Blocked by:** none

**Status:** done

**Architecture discussion (resolve before implementing):**

1. Settle condition: `wait_for_load_state("networkidle")` is the Firecrawl-style default but trackers/ads can keep a page busy forever; a selector wait on `body` is trivially true. Proposed: networkidle with a hard timeout falling back to current text, so a settle wait can never extend a visit past its budget. Decide the timeout and whether it is per-attempt (there are 2 attempts today).
2. Scroll termination: scroll to bottom until document height is stable for N rounds, capped by a step budget. This is distinct from `_humanise` (random 200-600 px scrolls for fingerprint), which stays for its own purpose; do not merge the two behaviours into one helper with two jobs.
3. Budget interaction: the fleet recycles a worker whose heartbeat stalls past 180 s while a batch is in flight, and drain targets carry a 90 s walk budget. A settle+scroll page must fit well inside both; pick numbers that cannot trip the recycle path spuriously.
4. Protocol shape: adding `wait_for_selector`/`wait_for_load_state` to the `PageLike` protocol in `render.py` affects every fake page in tests. Prefer the smallest protocol addition that the fixture can implement honestly (no fake ports: tests use a real browser against a loopback JS page).
5. Harvest timing: links are harvested with the same `evaluate` after scrolling, so link discovery improves too — confirm the link harvest runs once, after settling, not on the pre-scroll DOM.

- [x] `visit_page` waits on a condition (not a fixed sleep) and scrolls until stable before harvesting emails and links
- [x] Loopback JS fixture that injects its email only after scroll/late render is deposited with provenance
- [x] Static pages behave as today (no extra wait when content is already present)
- [x] Wait/scroll budgets are config knobs with defaults that cannot trip the fleet heartbeat recycle
- [x] Browser slice and acceptance tests pass; module-size and contract gates pass

**Decisions taken:** layered settle (networkidle bounded, then body selector, then DOM
mutation quiescence), every layer best-effort with harvest proceeding on timeout;
scroll-to-stable is separate from the fingerprint `_humanise`. Budgets are config knobs
(`browser_settle_ms`, `browser_scroll_steps`) shipped default-on as a behaviour fix.
