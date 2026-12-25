"""The export verb: paginate /api/emails and render TSV or JSONL."""

from __future__ import annotations

import argparse
import json
import sys
from typing import cast

from walkcroc.cli.client import Client


def _export_rows(client: Client, domain: str) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    offset = 0
    while True:
        page = client.emails(domain, limit=1000, offset=offset)
        batch = cast(list[dict[str, object]], page.get("emails") or [])
        rows.extend(batch)
        total = int(page.get("total") or len(rows))
        offset += len(batch)
        if not batch or offset >= total:
            return rows


def _row_lines(row: dict[str, object], fmt: str) -> list[str]:
    email = str(row.get("email") or row.get("label") or "")
    sources_obj: object = row.get("found_on") or []
    srcs = (
        [str(s) for s in cast(list[object], sources_obj)]
        if isinstance(sources_obj, list)
        else []
    )
    if fmt == "jsonl":
        return [json.dumps({"email": email, "found_on": srcs})]
    if srcs:
        return [f"{email}\t{src}" for src in srcs]
    return [f"{email}\t"]


def _format_rows(rows: list[dict[str, object]], fmt: str) -> str:
    lines = [line for row in rows for line in _row_lines(row, fmt)]
    return "\n".join(lines) + ("\n" if lines else "")


def cmd_export(client: Client, args: argparse.Namespace) -> int:
    text = _format_rows(_export_rows(client, args.domain), args.format)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0
