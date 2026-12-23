# 38: Continuous browser drainer decoupled from the cycle

**What to build:** The browser fleet is only fed inside a browser piece of the cycle: the piece reads `browser_queue.jsonl`, dispatches one batch, and blocks for its results. Between pieces (long HTTP/intel stretches) the 4 workers idle while the queue keeps growing, so browser work is turn-based and synchronous by construction. Add one `BrowserDrainer` thread owned by the daemon that is the sole owner of the browser queue for the daemon's lifetime: while rows exist it reads targets, dispatches a batch to the fleet, records results, prunes dead/asset rows, and repeats; when the queue is empty it waits on the stop event. The cycle stops generating browser pieces when the drainer owns the queue (a topology flag set by `serve`), so there is exactly one reader/writer and no read-rewrite race. Serialize `BrowserFleet.map_tasks` with a lock so a deep-walk piece and the drainer can never interleave batches. Publish drainer counters (pages rendered, emails, errors, batches) into the shared metrics so watch shows browser throughput between cycles, and keep shutdown ordered: stop event, finish in-flight batch, join bounded, then supervisor terminates the fleet.

**Blocked by:** none

**Status:** ready-for-agent

- [ ] Drainer thread owns the browser queue and keeps the fleet fed while HTTP/intel run
- [ ] Cycle emits no browser pieces when the drainer owns the queue; one owner, no queue race
- [ ] `BrowserFleet.map_tasks` serialized so concurrent callers cannot interleave batches
- [ ] Drainer counters appear in state.json/watch; queue length trends down under load
- [ ] Shutdown: drainer stops on the event, joins bounded, fleet terminated with no orphans
- [ ] Test with a real fleet (`worker_fn`) and a temp frontier: queued rows drain, results are written, drainer stops on the event
