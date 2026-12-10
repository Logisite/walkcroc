"""Live walk view: behaviour-sliced worker panes, stdlib curses only."""
from __future__ import annotations

import json
import time
from collections import deque
from pathlib import Path

BEHAVIOURS = ("http", "browser", "deep", "clone")


class WatchState:
    def __init__(self, out_dir: Path):
        self.out_dir = Path(out_dir)
        self.offsets: dict[str, int] = {}
        self.http: dict[str, dict] = {}
        self.browser: dict[str, dict] = {}
        self.deep: dict[str, dict] = {}
        self.failures: deque[dict] = deque(maxlen=30)
        self.events: deque[str] = deque(maxlen=40)
        self.log_tail: deque[str] = deque(maxlen=30)
        self.started = time.time()

    def _read_new(self, name: str) -> list[dict]:
        import json as _j

        p = self.out_dir / name
        if not p.exists():
            return []
        off = self.offsets.get(name, 0)
        size = p.stat().st_size
        if size < off:
            off = 0
        out = []
        with open(p, "r", errors="ignore") as fh:
            fh.seek(off)
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(_j.loads(line))
                    except Exception:
                        pass
            self.offsets[name] = fh.tell() if size >= off else size
        return out

    def poll(self) -> None:
        now = time.time()
        for r in self._read_new("results.jsonl"):
            d = r.get("domain", "")
            if d:
                self.http[d] = {"url": r.get("final_url") or r.get("url", ""), "depth": r.get("depth", 0),
                                "emails": len(r.get("emails") or []), "ts": float(r.get("ts", now) or now)}
            for e in r.get("emails") or []:
                if isinstance(e, dict):
                    self.events.appendleft(f"http {d} +{e.get('email', '')}")
        for r in self._read_new("browser_results.jsonl"):
            w = str(r.get("worker") or r.get("domain") or "browser")
            self.browser[w] = {"url": r.get("url", ""), "emails": len(r.get("emails") or []),
                               "error": r.get("error", ""), "ts": float(r.get("ts", now) or now)}
            for e in r.get("emails") or []:
                self.events.appendleft(f"browser[{w}] +{e}")
        for r in self._read_new("deep_results.jsonl"):
            w = str(r.get("worker") or r.get("domain") or "deep")
            self.deep[w] = {"url": r.get("url", ""), "domain": r.get("domain", ""),
                            "emails": len(r.get("emails") or []), "error": r.get("error", ""),
                            "ts": float(r.get("ts", now) or now)}
            for e in r.get("emails") or []:
                self.events.appendleft(f"deep[{w}] +{e}")
        for r in self._read_new("failures.jsonl"):
            self.failures.appendleft(r)
            self.events.appendleft(f"FAIL {r.get('lane', '')} {r.get('url', '')} :: {str(r.get('error', ''))[:70]}")

    def workers(self, behaviour: str) -> list[dict]:
        now = time.time()
        if behaviour == "http":
            rows = [{"id": d, "label": d, "url": v["url"], "depth": v["depth"],
                     "emails": v["emails"], "age": now - v["ts"]} for d, v in self.http.items()]
        elif behaviour == "browser":
            rows = [{"id": k, "label": f"browser {k}", "url": v["url"], "depth": "-",
                     "emails": v["emails"], "age": now - v["ts"]} for k, v in self.browser.items()]
        elif behaviour == "deep":
            rows = [{"id": k, "label": f"deep {k}", "url": v["url"], "depth": "-",
                     "emails": v["emails"], "age": now - v["ts"]} for k, v in self.deep.items()]
        else:
            rows = []
            clones = self.out_dir / "clones"
            if clones.exists():
                for c in sorted(clones.iterdir()):
                    if c.is_dir():
                        rows.append({"id": c.name, "label": f"clone {c.name}", "url": str(c),
                                     "depth": "-", "emails": 0, "age": 0})
        return sorted(rows, key=lambda r: (r["age"], r["label"]))


def render_lines(state: WatchState, behaviour: str, selected: int, width: int, height: int,
                 header_right: str = "") -> list[str]:
    left_w = max(24, width // 3)
    rows: list[str] = []
    head = f" WalkCroc watch  [{behaviour}]"
    rows.append((head + " " * max(0, width - len(head) - len(header_right)) + header_right)[:width])
    rows.append("─" * width)
    sel_rows = state.workers(behaviour)
    left_lines = [f" {b}{'*' if b == behaviour else ' '} ({len(state.workers(b))})" for b in BEHAVIOURS]
    left_lines.append("")
    for i, r in enumerate(sel_rows[: height - 8]):
        mark = "▶" if i == selected else " "
        left_lines.append(f"{mark} {r['label'][:left_w - 4]}")
    detail = []
    if 0 <= selected < len(sel_rows):
        r = sel_rows[selected]
        detail.append(f"worker   {r['label']}")
        detail.append(f"url      {r['url']}")
        detail.append(f"depth    {r['depth']}   emails_here {r['emails']}   last {r['age']:.0f}s ago")
    else:
        detail.append("no worker selected")
    detail.append("")
    detail.append("recent events")
    for e in list(state.events)[:12]:
        detail.append(" " + e)
    if state.failures:
        detail.insert(4, f"failures {len(state.failures)} (latest first)")
    for i in range(max(len(left_lines), len(detail), height - 4)):
        lft = left_lines[i] if i < len(left_lines) else ""
        rgt = detail[i] if i < len(detail) else ""
        rows.append((lft.ljust(left_w) + "│" + rgt)[:width])
    rows.append("─" * width)
    rows.append(" q quit   tab/1-4 behaviour   up/k down/j select   space pause"[:width])
    return rows[:height]


def run_watch(out_dir: Path) -> int:
    import curses

    state = WatchState(out_dir)
    behaviour = "http"
    selected = 0
    paused = False

    def main(stdscr):
        nonlocal behaviour, selected, paused
        try:
            curses.curs_set(0)
        except Exception:
            pass
        stdscr.timeout(700)
        while True:
            if not paused:
                state.poll()
            h, w = stdscr.getmaxyx()
            rows_now = state.workers(behaviour)
            selected = max(0, min(selected, max(0, len(rows_now) - 1)))
            lines = render_lines(state, behaviour, selected, w, h)
            stdscr.erase()
            for y, line in enumerate(lines):
                try:
                    stdscr.addstr(y, 0, line[:w])
                except curses.error:
                    pass
            stdscr.refresh()
            ch = stdscr.getch()
            if ch in (ord("q"), 27):
                break
            elif ch == ord("\t"):
                behaviour = BEHAVIOURS[(BEHAVIOURS.index(behaviour) + 1) % len(BEHAVIOURS)]
                selected = 0
            elif ch in (ord("1"), ord("2"), ord("3"), ord("4")):
                behaviour = BEHAVIOURS[ch - ord("1")]
                selected = 0
            elif ch in (curses.KEY_UP, ord("k")):
                selected = max(0, selected - 1)
            elif ch in (curses.KEY_DOWN, ord("j")):
                selected += 1
            elif ch == ord(" "):
                paused = not paused
        return 0

    return curses.wrapper(main)


def cmd_watch(args) -> int:
    from .stats import _default_out_dir

    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    import sys

    if not sys.stdout.isatty():
        st = WatchState(out_dir)
        st.poll()
        for line in render_lines(st, "http", 0, 100, 24):
            print(line)
        return 0
    return run_watch(out_dir)
