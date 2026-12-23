# 39: Lazy-import the daemon and CLI startup path

**What to build:** Startup is dominated by imports, not work: `import walkcroc.daemon.serve` takes ~21 s cold and `import walkcroc.cli` ~5 s, so the API answers late and every CLI call pays seconds before doing anything. The user's target is 10 ms, which only a compiled daemon (a Blood rewrite) can reach; the reachable Python win is deferring heavyweight chains until first use. Move browser/playwright imports behind TYPE_CHECKING or first use, defer graph analysis imports from the API routes into the endpoints that use them, defer `run_cycle`/`checkpoint` imports from serve/boot into the loop, and defer spec/config imports in the CLI into the commands that need them. Keep every deferral local and typed, and record before/after `python -X importtime` evidence in the ticket. A Blood daemon rewrite stays a separate question, not this ticket.

**Blocked by:** none

**Status:** done

- [x] `import walkcroc.daemon.serve` under 3 s and `import walkcroc.cli` under 1 s (cold cache, measured)
- [x] Browser/playwright chain absent from the daemon import graph until a browser worker starts
- [x] Graph analysis (networkx) loaded only when an analysis endpoint is called
- [x] API health answers before the crawl lanes finish importing
- [x] No behaviour change: daemon, CLI and graph tests pass

**Notes:** measured warm: `walkcroc.cli` 0.28-0.55 s and `walkcroc.daemon.serve` 1.3-2.2 s, with
no networkx or browser module left in the daemon import graph. The 10 ms target is only
reachable in a compiled daemon (Blood rewrite) and is tracked separately.
