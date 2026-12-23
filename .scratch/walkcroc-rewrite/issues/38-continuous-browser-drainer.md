# 38: Continuous browser drainer decoupled from the cycle

**What to build:** The browser fleet is only fed inside a browser piece of the cycle: the piece reads `browser_queue.jsonl`, dispatches one batch, and blocks for its results. Between pieces (long HTTP/intel stretches) the 4 workers idle while the queue keeps growing, so browser work is turn-based and synchronous by construction. Add one `BrowserDrainer` thread owned by the daemon that is the sole owner of the browser queue for the daemon's lifetime: while rows exist it reads targets, dispatches a batch to the fleet, records results, prunes dead/asset rows, and repeats; when the queue is empty it waits on the stop event. The cycle stops generating browser pieces when the drainer owns the queue (a topology flag set by `serve`), so there is exactly one reader/writer and no read-rewrite race. Serialize `BrowserFleet.map_tasks` with a lock so a deep-walk piece and the drainer can never interleave batches. Publish drainer counters (pages rendered, emails, errors, batches) into the shared metrics so watch shows browser throughput between cycles, and keep shutdown ordered: stop event, finish in-flight batch, join bounded, then supervisor terminates the fleet.

**Blocked by:** none

**Status:** done

- [x] Drainer thread owns the browser queue and keeps the fleet fed while HTTP/intel run
- [x] Cycle emits no browser pieces when the drainer owns the queue; one owner, no queue race
- [x] `BrowserFleet.map_tasks` serialized so concurrent callers cannot interleave batches
- [x] Drainer counters appear in state.json/watch; queue length trends down under load
- [x] Shutdown: drainer stops on the event, joins bounded, fleet terminated with no orphans
- [x] Test with a real fleet (`worker_fn`) and a temp frontier: queued rows drain, results are written, drainer stops on the event

**Notes:** deployed and observed: drain batches=2 pages=182 emails=1 errors=0 with the queue
falling 847 -> 805 and browser_results.jsonl growing. Two fleet bugs surfaced and were fixed
in the same work: a worker dying mid-task left map_tasks waiting forever (now the batch is
abandoned and retried), and the camoucat host GPU probe timed out killing workers (now
block_webgl is configurable and the worker requeues on a failed launch).
