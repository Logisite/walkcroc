# 01: Acceptance harness on the deployed package

**What to build:** One fixture site served on loopback, driven through a full real mega cycle of the deployed crawler, asserting the behaviours the rewrite must preserve: pass-1 surface email find, budget cut leaving a partial domain with queued branches, deepen find at depth, browser drain mini-walk find on a JS page, clone header find, and one forced failure recorded with both attempts in the failure log.

**Blocked by:** None (can start immediately).

**Status:** done

- [x] Harness runs green against the deployed package in a temp out-dir with real frontier and graph adapters
- [x] Partial domain after budget cut has its branch durably queued and resumes next cycle
- [x] Forced failure appears in the failure log with lane, url, attempt count, and error text
- [x] Expected results recorded as the baseline later slices are measured against
