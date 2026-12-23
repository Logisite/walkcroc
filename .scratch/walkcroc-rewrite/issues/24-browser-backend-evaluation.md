# 24: Browser backend evaluation (nodriver/zendriver vs Camoufox)

**What to build:** An evidence-based evaluation of alternative browser backends behind the fleet port: nodriver (CDP-direct Chrome, no WebDriver layer), its maintained fork zendriver, and Patchright (Playwright drop-in), benchmarked against Camoufox on the fixture corpus plus a hard-target set (Cloudflare/Turnstile-gated pages, deep fingerprint checks). Measure success rate, memory per browser, startup latency, and licence constraints (nodriver is AGPL; check zendriver terms). Deliverable is a benchmark report in the repo docs and a decision record: keep Camoufox, add a second backend selectable per profile, or switch. No production behaviour change lands in this ticket.

**Blocked by:** 20

**Status:** done

- [x] Benchmark harness runs all candidate backends against the same fixture and hard-target sets
- [x] Report records success, latency, memory, and licence findings per backend
- [x] Decision recorded: keep, add, or switch, with the follow-up implementation ticket specified
