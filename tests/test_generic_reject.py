#!/usr/bin/env python3
"""Generic-localpart reject tests.

The canonical list is src/leadcrawler/core/generic_localparts.txt.
Every entry must classify as "generic" in BOTH classifiers the deposit
paths use (parse.extract._classify for page deposits,
engine.scheduler._reclassify for browser/deep deposits + reorg prune),
and named-person controls must NOT classify as generic.

Run:  PYTHONPATH=src python3 -m pytest tests/test_generic_reject.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from leadcrawler.core.config import GENERIC_LOCALPARTS  # noqa: E402
from leadcrawler.engine.scheduler import _reclassify  # noqa: E402
from leadcrawler.parse.extract import _classify  # noqa: E402

LIST_FILE = ROOT / "src" / "leadcrawler" / "core" / "generic_localparts.txt"
SEEDS = {"acme-vendor.com"}


def _entries() -> list[str]:
    out = []
    for line in LIST_FILE.read_text(encoding="utf-8").splitlines():
        w = line.strip().lower()
        if w and not w.startswith("#"):
            out.append(w)
    return out


def test_list_is_substantial_and_unique():
    entries = _entries()
    assert len(entries) >= 100, f"only {len(entries)} generic entries"
    assert len(entries) == len(set(entries)), "duplicate entries in generic list"
    for e in entries:
        assert e == e.lower() and "@" not in e and " " not in e, e
    # the loaded runtime set must contain the whole file list
    assert set(entries) <= set(GENERIC_LOCALPARTS)


def test_every_listed_localpart_is_rejected_as_generic():
    bad = []
    for e in _entries():
        addr = f"{e}@acme-vendor.com"
        if _classify(addr, "acme-vendor.com") != "generic":
            bad.append(f"{e}: {_classify(addr, 'acme-vendor.com')}")
        if _reclassify(addr, SEEDS) != "generic":
            bad.append(f"{e} (reclassify): {_reclassify(addr, SEEDS)}")
    assert not bad, "listed generics not rejected: " + "; ".join(bad)


def test_named_person_controls_are_not_generic():
    for addr, want in [
        ("sneha@acme-vendor.com", "personal"),
        ("jane.doe@acme-vendor.com", "personal"),
        ("maria.lopez@acme-vendor.com", "personal"),
        ("sneha@gmail.com", "personal_freemail"),
    ]:
        assert _classify(addr, "acme-vendor.com") == want, addr
        assert _reclassify(addr, SEEDS) != "generic", addr
