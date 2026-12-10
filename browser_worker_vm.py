#!/usr/bin/env python3
"""Camoufox browser worker — runs ON THE VM (Way 1), not locally.

Consumes the local engine's browser_queue.jsonl (or any targets file with
one URL per line / {"url": ...} JSON lines), renders each page in a FRESH
context, extracts emails (text + mailto + Cloudflare cfemail decode),
optionally follows one priority link (about/team/contact/careers), and
appends results JSONL. Direct egress by default; --proxy opts into the
local reverse-tunnel proxy (http://127.0.0.1:18080 on the VM).

Deploy:  gshell cp browser_worker_vm.py remote:~/hacks/jobs/browser_worker_vm.py
Run:     cs '~/hacks/venv/bin/python ~/hacks/jobs/browser_worker_vm.py \
           --targets /tmp/browser_queue.jsonl --out /tmp/out/browser-results.jsonl'
Pull:    gshell cp remote:/tmp/out/browser-results.jsonl /tmp/opencode/
"""
import argparse
import json
import pathlib
import re

from camoufox.sync_api import Camoufox

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FOLLOW_RE = r"(about|team|contact|career|manifesto|company|author)"


def cf_decode(hexstr):
    try:
        b = bytes.fromhex(hexstr)
        return "".join(chr(x ^ b[0]) for x in b[1:])
    except Exception:
        return ""


def scan_page(page, url):
    resp = page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    page.wait_for_timeout(2000)
    try:
        body = page.inner_text("body")[:30000]
    except Exception:
        body = ""
    try:
        mailtos = page.evaluate("() => Array.from(document.querySelectorAll('a[href^=\"mailto:\"]')).map(a => a.getAttribute('href'))") or []
    except Exception:
        mailtos = []
    try:
        cfs = page.evaluate("() => Array.from(document.querySelectorAll('[data-cfemail]')).map(e => e.getAttribute('data-cfemail'))") or []
    except Exception:
        cfs = []
    emails = set(EMAIL_RE.findall(body))
    for m in mailtos:
        emails.update(EMAIL_RE.findall(m))
    for h in cfs:
        d = cf_decode(h)
        if "@" in d:
            emails.add(d)
    return {"status": resp.status if resp else None, "url": page.url, "title": page.title(),
            "emails": sorted(emails), "mailtos": mailtos, "head": body[:300].replace("\n", " ")}


def load_targets(path):
    out = []
    for line in pathlib.Path(path).read_text(errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                if obj.get("url"):
                    out.append(obj["url"])
                continue
            except Exception:
                pass
        out.append(line)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--targets", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--proxy", default=None, help="e.g. http://127.0.0.1:18080 (reverse-tunnel proxy on VM)")
    ap.add_argument("--follow", action="store_true", help="follow first about/team/contact/career link per page")
    ap.add_argument("--no-follow", dest="follow", action="store_false")
    ap.set_defaults(follow=True)
    args = ap.parse_args()

    targets = load_targets(args.targets)
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fout = open(out, "a", encoding="utf-8")

    launch_kwargs = dict(headless=True, humanize=True, os="linux", locale="en-US")
    if args.proxy:
        launch_kwargs["proxy"] = {"server": args.proxy}

    with Camoufox(**launch_kwargs) as browser:
        for url in targets:
            rec = {"url": url}
            ctx = browser.new_context()  # fresh device profile per target
            try:
                page = ctx.new_page()
                rec["main"] = scan_page(page, url)
                if args.follow:
                    try:
                        links = page.evaluate(
                            "re => Array.from(document.querySelectorAll('a[href]')).map(a => a.href).filter(h => new RegExp(re).test(h)).slice(0, 5)",
                            FOLLOW_RE)
                    except Exception:
                        links = []
                    base = url.rstrip("/")
                    follow = [h for h in (links or []) if h.startswith("http") and h.rstrip("/") != base]
                    if follow:
                        rec["follow_url"] = follow[0]
                        rec["follow"] = scan_page(page, follow[0])
            except Exception as e:
                rec["error"] = str(e)[:250]
            finally:
                ctx.close()
            fout.write(json.dumps(rec) + "\n")
            fout.flush()
            print(f"done {url} emails={rec.get('main', {}).get('emails')} follow={rec.get('follow', {}).get('emails')}", flush=True)
    fout.close()
    print(f"BROWSER_WORKER_DONE -> {out}", flush=True)


if __name__ == "__main__":
    main()
