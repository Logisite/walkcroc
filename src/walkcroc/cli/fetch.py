"""The fetch verb: one on-demand scrape through the daemon API."""

from __future__ import annotations

import argparse
import json
import sys

from walkcroc.cli.client import Client


def cmd_fetch(client: Client, args: argparse.Namespace) -> int:
    payload = client.scrape(args.url)
    if payload.get("error"):
        sys.stderr.write(f"{payload['error']}\n")
        return 1
    if args.json:
        sys.stdout.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(f"{payload.get('text') or ''}\n")
    return 0
