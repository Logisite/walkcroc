# 37: Browser lane starves behind http/intel and re-retries dead queue rows

**What to build:** The browser lane almost never runs: a spec's work is ordered http, then intel, then browser/clone, so 20 HTTP domains at up to 180 s each plus the intel collectors fill a cycle before the browser section is reached, and frequent restarts drop the cycle before it gets there. Meanwhile every HTTP failure is appended to the browser queue while `select_targets` skips dead 4xx rows without removing them, so the queue only grows (404/401/406 and assets are re-skipped every cycle, and 4xx retries cannot succeed in a browser). Move browser work ahead of the intel lanes (or give it its own cycle), drop dead/asset rows during the queue rewrite, and cap batches per cycle so one lane cannot monopolize it. Evidence: `browser_results.jsonl` untouched since 12-13 while 4 workers sit idle, no `browser` entry in daemon metrics, queue at ~1,077 entries and rising.

**Blocked by:** none

**Status:** done

- [x] Browser quanta run in a cycle before the intel lanes
- [x] Dead 4xx and asset rows are removed from the browser queue, not just skipped
- [ ] Queue length trends down in watch with the fleet working
- [x] Test covers the ordering and the queue rewrite

**Note:** the live queue-drain observation is a VM check: this sandbox cannot launch the paired browser (pre-existing failure at HEAD), so it is covered by the prune and ordering tests instead.
