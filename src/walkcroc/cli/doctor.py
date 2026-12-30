"""Doctor CLI: thin client over the daemon's own /api/doctor report."""

from __future__ import annotations

import argparse
import json
import sys

from walkcroc.cli.client import Client, ClientError


def cmd_doctor(client: Client, _args: argparse.Namespace) -> int:
    try:
        payload = client.doctor()
    except ClientError as e:
        sys.stderr.write(f"daemon unreachable: {e}\n")
        return 1
    sys.stdout.write(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n")
    return 0
