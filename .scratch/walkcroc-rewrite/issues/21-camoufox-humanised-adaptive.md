# 21: Humanised adaptive browser behaviour

**What to build:** Make fleet browsing behaviour per-worker and adaptive: each worker carries its own behaviour profile (fingerprint, viewport, locale already per-device; add humanised scroll/dwell/jitter between page actions so pages are read like a person, not hammered), an adaptive stall watchdog that abandons a page at its deadline and returns the piece to the durable queue, timing budgets enforced at page boundaries, and backoff when a target repeatedly stalls so one slow site cannot monopolise a worker. A killed or hung worker is recycled by the supervisor with a structured event and its page returns for retry.

**Blocked by:** 20

**Status:** done

- [x] Workers browse with randomised humanised pacing (scroll, dwell, jitter) drawn from per-worker profiles, changed on respawn
- [x] A page exceeding its deadline is abandoned at the page boundary, counted, and its queue piece is retried later instead of hanging the batch
- [x] Stuck workers are recycled with an event; repeated target stalls back off instead of poison-looping
- [x] VM browser leg green with the new behaviour (fixture JS email still found and deposited)
