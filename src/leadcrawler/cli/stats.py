"""Stats, emails and tree commands: assessment without raw SQL."""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

from ..core.config import PROJECT_ROOT


def _default_out_dir() -> Path:
    return PROJECT_ROOT / "leads" / "crawl-output"


def _read_stats(out_dir: Path) -> dict:
    stats: dict = {"out_dir": str(out_dir)}
    frontier = out_dir / "frontier.db"
    if frontier.exists():
        try:
            c = sqlite3.connect(frontier)
            stats["frontier"] = {
                "domains": dict(c.execute("SELECT status,COUNT(*) FROM domains GROUP BY status").fetchall()),
                "visited_urls": c.execute("SELECT COUNT(*) FROM visited").fetchone()[0],
            }
        except Exception as e:  # noqa: BLE001
            stats["frontier_error"] = str(e)[:160]
    graph = out_dir / "graph.db"
    if graph.exists():
        try:
            c = sqlite3.connect(graph)
            email_kinds: dict[str, int] = {}
            for (props,) in c.execute("SELECT props FROM nodes WHERE kind='email'"):
                k = json.loads(props or "{}").get("kind", "unclassified")
                email_kinds[k] = email_kinds.get(k, 0) + 1
            stats["graph"] = {
                "nodes_by_kind": dict(c.execute("SELECT kind,COUNT(*) FROM nodes GROUP BY kind").fetchall()),
                "edges": c.execute("SELECT COUNT(*) FROM edges").fetchone()[0],
                "email_kinds": email_kinds,
            }
        except Exception as e:  # noqa: BLE001
            stats["graph_error"] = str(e)[:160]
    # lane output files + last reorganisation (so assessment never needs raw SQL)
    files: dict[str, int] = {}
    for name in ("results.jsonl", "deep_results.jsonl", "browser_results.jsonl", "browser_queue.jsonl", "failures.jsonl"):
        p = out_dir / name
        if p.exists():
            files[name] = sum(1 for l in p.read_text(errors="ignore").splitlines() if l.strip())
    if files:
        stats["files"] = files
    reorg = out_dir / "reorg-report.json"
    if reorg.exists():
        try:
            rep = json.loads(reorg.read_text(errors="ignore"))
            rep["age_seconds"] = round(time.time() - float(rep.get("ts", 0)), 1)
            stats["reorganise"] = rep
        except Exception:
            pass
    results = out_dir / "results.jsonl"
    if results.exists():
        kinds: dict[str, int] = {}
        pages = 0
        domains_with_emails: set[str] = set()
        for line in results.read_text(errors="ignore").splitlines():
            if not line.strip():
                continue
            pages += 1
            try:
                rec = json.loads(line)
            except Exception:
                continue
            for hit in rec.get("emails", []) or []:
                k = hit.get("kind", "?") if isinstance(hit, dict) else "?"
                kinds[k] = kinds.get(k, 0) + 1
                if rec.get("domain"):
                    domains_with_emails.add(rec["domain"])
        stats["results"] = {"pages": pages, "email_kinds": kinds,
                            "domains_with_emails": len(domains_with_emails)}
    disc = PROJECT_ROOT / "leads" / "discovered-domains.tsv"
    if disc.exists():
        stats["discovered_domains"] = sum(1 for l in disc.read_text(errors="ignore").splitlines() if l.strip())
    state = out_dir / "state.json"
    if state.exists():
        try:
            stats["state"] = json.loads(state.read_text(errors="ignore"))
        except Exception:
            pass
    pid_file = out_dir / "crawler.pid"
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            import os
            os.kill(pid, 0)
            stats["crawler_pid"] = pid
            stats["crawler_running"] = True
        except Exception:
            stats["crawler_running"] = False
    return stats


def cmd_emails(args) -> int:
    """List graph emails with kind + provenance (replaces ad-hoc SQL).
    --random N samples N randomly; otherwise first N by address."""
    import random

    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    db = out_dir / "graph.db"
    if not db.exists():
        print(f"emails: no graph.db at {db}", file=sys.stderr)
        return 1
    c = sqlite3.connect(db)
    rows = c.execute("SELECT id,label,props FROM nodes WHERE kind='email'").fetchall()
    want = (args.kind or "all").lower()
    picked = []
    for nid, label, props in rows:
        kind = json.loads(props or "{}").get("kind", "unclassified")
        if want == "all" or kind == want:
            picked.append((nid, label, kind))
    print(f"# {len(picked)} emails matching kind={want} (graph total {len(rows)})")
    if args.random:
        picked = random.sample(picked, min(args.random, len(picked)))
    else:
        picked = sorted(picked, key=lambda r: r[1])[: args.limit or 20]
    for nid, label, kind in picked:
        src = c.execute("SELECT source FROM edges WHERE dst=? LIMIT 1", (nid,)).fetchone()
        print(f"{label}\t{kind}\t{src[0] if src else '-'}")
    return 0


def _tree_nodes(out_dir: Path, domain: str) -> list[dict]:
    import urllib.parse

    reg = domain.lower().removeprefix("www.").rstrip("/")
    if "." in reg:
        reg = ".".join(reg.split(".")[-2:])

    def host_of(u: str) -> str:
        return (urllib.parse.urlparse(u).hostname or "").lower()

    def own(rec_domain: str, url: str) -> bool:
        if rec_domain and (rec_domain == domain or rec_domain.removeprefix("www.") == reg):
            return True
        h = host_of(url)
        return h == reg or h.endswith("." + reg)

    nodes: dict[str, dict] = {}
    results = out_dir / "results.jsonl"
    if results.exists():
        for line in results.read_text(errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            url = r.get("final_url") or r.get("url", "")
            if not url or not own(r.get("domain", ""), url):
                continue
            mails = [e.get("email", "") for e in (r.get("emails") or []) if isinstance(e, dict)]
            nodes[url] = {"url": url, "depth": int(r.get("depth", 0) or 0), "emails": mails,
                          "src": "http", "ts": float(r.get("ts", 0) or 0), "queued": False}
    for fname, src in (("browser_results.jsonl", "browser"), ("deep_results.jsonl", "deep")):
        f = out_dir / fname
        if not f.exists():
            continue
        for line in f.read_text(errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            url = r.get("url", "")
            if not url or url in nodes or not own(r.get("domain", ""), url):
                continue
            depth = len([p for p in urllib.parse.urlparse(url).path.split("/") if p])
            nodes[url] = {"url": url, "depth": depth, "emails": list(r.get("emails") or []),
                          "src": src, "ts": float(r.get("ts", 0) or 0), "queued": False}
    qdb = out_dir / "frontier.db"
    if qdb.exists():
        try:
            c = sqlite3.connect(qdb)
            for url, depth in c.execute(
                    "SELECT url, depth FROM queued_urls WHERE domain=? OR domain=?", (domain, reg)):
                if url not in nodes:
                    nodes[url] = {"url": url, "depth": int(depth or 0), "emails": [],
                                  "src": "queued", "ts": 0.0, "queued": True}
                else:
                    nodes[url]["queued"] = True
        except Exception:
            pass
    return sorted(nodes.values(), key=lambda n: (n["depth"], n["ts"], n["url"]))


def cmd_tree(args) -> int:
    import html as html_lib
    import urllib.parse

    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    nodes = _tree_nodes(out_dir, args.domain)
    if not nodes:
        print(f"tree: no walk recorded for {args.domain} in {out_dir}")
        return 0
    max_depth = max(n["depth"] for n in nodes)

    def label(n: dict) -> str:
        p = urllib.parse.urlparse(n["url"])
        path = p.path or "/"
        lab = path if n["url"].count("/") > 2 else n["url"]
        if n["emails"]:
            lab += "  [" + ", ".join(n["emails"]) + "]"
        if n["queued"]:
            lab += "  (queued)"
        return lab

    if args.html:
        parts = ["<!doctype html><meta charset=utf-8><title>Walk tree: "
                 + html_lib.escape(args.domain) + "</title>",
                 "<style>body{font:13px/1.5 monospace;margin:16px}li{margin:2px 0}"
                 ".q{opacity:.55;border:1px dashed #999;padding:0 4px}"
                 ".m{color:#06c}.p{color:#070;font-weight:bold}details{margin-left:14px}</style>",
                 f"<h3>{html_lib.escape(args.domain)}: {len(nodes)} pages, max depth {max_depth}</h3>"]
        open_lvl = 0
        parts.append("<ul>")
        for n in nodes:
            lvl = min(n["depth"], open_lvl + 1) if open_lvl else 0
            if lvl > open_lvl:
                parts.append("<ul>")
            elif lvl < open_lvl:
                parts.append("</ul>" * (open_lvl - lvl))
            open_lvl = lvl
            cls = " class=q" if n["queued"] else ""
            mail = f' <span class=m>{html_lib.escape(", ".join(n["emails"]))}</span>' if n["emails"] else ""
            parts.append(f'<li title="{html_lib.escape(n["url"])}"{cls}>'
                         f'{html_lib.escape(label(n).split("  [")[0])}{mail} '
                         f'<span class=p>[{html_lib.escape(n["src"])} d{n["depth"]}]</span></li>')
        parts.append("</ul>" * (open_lvl + 1))
        Path(args.html).write_text("\n".join(parts), encoding="utf-8")
        print(f"tree: wrote {args.html} ({len(nodes)} pages, max depth {max_depth})")
        return 0
    print(f"{args.domain}: {len(nodes)} pages, max depth {max_depth}")
    for n in nodes:
        src = "queued" if n["queued"] and n["src"] == "queued" else n["src"]
        print("  " * n["depth"] + f"[{src} d{n['depth']}] {label(n)}")
    return 0


def cmd_stats(args) -> int:
    print(json.dumps(_read_stats(Path(args.out_dir) if args.out_dir else _default_out_dir()), indent=2))
    return 0


