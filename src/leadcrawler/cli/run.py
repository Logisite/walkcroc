"""Crawl and mega runners."""
from __future__ import annotations


def cmd_mega(args) -> int:
    """One orchestrated crawler: httpx lane + Camoufox lane + intel + graph."""
    # --clone-lane / --clone-orgs are consumed here, rest passes to engine.
    mega_args = [a for a in (args.mega_args or [])]
    clone_orgs: list[str] = []
    clone_lane = False
    cleaned = []
    i = 0
    while i < len(mega_args):
        a = mega_args[i]
        if a == "--clone-lane":
            clone_lane = True
            i += 1
        elif a.startswith("--clone-orgs="):
            clone_orgs += [o.strip() for o in a.split("=", 1)[1].split(",") if o.strip()]
            i += 1
        elif a == "--clone-orgs" and i + 1 < len(mega_args):
            clone_orgs += [o.strip() for o in mega_args[i + 1].split(",") if o.strip()]
            i += 2
        else:
            cleaned.append(a)
            i += 1
    args.mega_args = cleaned
    from ..core.config import load_config_from_env
    from ..engine.mega import MegaCrawler
    from .cli import apply_args, build_parser as engine_parser, collect_domains

    cfg = load_config_from_env()
    eargs = engine_parser().parse_args(args.mega_args or [])
    apply_args(cfg, eargs)
    cfg.ensure_dirs()
    import logging as _logging
    import signal as _signal
    import sys as _sys
    import threading as _threading
    import time as _time

    _logging.basicConfig(
        level=_logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[_logging.StreamHandler(_sys.stderr),
                  _logging.FileHandler(cfg.out_path(cfg.log_name), encoding="utf-8")],
    )
    log = _logging.getLogger("leadcrawler.mega")
    stop_event = _threading.Event()

    def _handler(signum, frame):  # noqa: ANN001 - signal signature
        log.info("signal %s: finishing current page, then stopping", signum)
        stop_event.set()

    _signal.signal(_signal.SIGINT, _handler)
    _signal.signal(_signal.SIGTERM, _handler)
    (cfg.out_path("crawler.pid")).write_text(str(__import__("os").getpid()))

    if clone_lane:
        cfg.clone_lane = True
    mega = MegaCrawler(cfg, stop_event=stop_event)
    try:
        cycle = 0
        while not stop_event.is_set() and not cfg.out_path(cfg.stop_name).exists():
            cycle += 1
            log.info("=== mega cycle %d ===", cycle)
            domains = collect_domains(eargs, cfg)
            if not domains:
                log.warning("collect_domains returned 0 domains (check INTERNSHIP_ROOT=%s); "
                            "scheduler scoping disabled this cycle", PROJECT_ROOT)
            mega.engine.seed_domains = {
                d.lower().split(":")[0].removeprefix("www.") for d in domains}
            pending = mega.pending_domains(domains, cap=eargs.max_domains)
            # deep lane walks this cycle's pending domains in the browser
            deep_domains: list[str] = list(pending) if cfg.deep_lane else []
            if not pending and eargs.continuous:
                log.info("no pending domains; sleeping")
            try:
                stats = mega.run_cycle(pending, clone_orgs=clone_orgs or None,
                                       deep_domains=deep_domains or None)
                log.info("mega cycle %d: %s", cycle, stats)
            except Exception:  # noqa: BLE001 - a dead cycle never kills the mega loop
                log.exception("mega cycle %d crashed; continuing", cycle)
            if not eargs.continuous:
                break
            waited = 0
            while waited < (eargs.cycle_sleep or 180) and not stop_event.is_set():
                if cfg.out_path(cfg.stop_name).exists():
                    break
                _time.sleep(min(5, (eargs.cycle_sleep or 180) - waited))
                waited += 5
    finally:
        mega.close()
    return 0


def cmd_crawl(args) -> int:
    from .cli import main as engine_main

    # Everything after `crawl` belongs to the engine parser. REMAINDER can
    # also capture `--` itself; drop a leading separator if present.
    rest = list(args.crawl_args or [])
    if rest and rest[0] == "--":
        rest = rest[1:]
    return int(engine_main(rest))


