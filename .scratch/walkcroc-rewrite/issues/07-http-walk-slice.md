# 07: HTTP walk slice

**What to build:** The core walk as the last slice to move: homepage, sitemap (capped, priority-first) and Common Crawl fallback seeds, priority heap over the persistent branch queue, robots and pacing preserved, js-empty and failed pages queued for the browser slice as frontier data, and the deepen pass (reopen yielding domains, larger budgets) as its own submodule.

**Blocked by:** 03 (registry, bootstrap, ctx proven by the pilot).

**Status:** done

- [x] Pass 1 finds fixture surface emails and leaves partial domains with durable branches on budget cut
- [x] Resume drains recorded branches before new seeds
- [x] Deepen finds the fixture depth email on a yielding domain and does not run on zero-yield domains
- [x] Acceptance harness HTTP legs green
