#!/usr/bin/env python3
"""Generic-localpart reject tests.

The canonical list is src/walkcroc/kernel/generic_localparts.txt.
Every entry must classify as "generic" in BOTH classifiers the deposit
paths use (kernel.fetch.extract._classify for page deposits,
kernel.scheduling.reclassify for browser/deep deposits + reorg prune),
and named-person controls must NOT classify as generic.

Run:  uv run pytest tests/kernel/test_generic_reject.py
"""

from pathlib import Path

from walkcroc.kernel.config import GENERIC_LOCALPARTS
from walkcroc.kernel.fetch.extract import _classify
from walkcroc.kernel.scheduling import reclassify

ROOT = Path(__file__).resolve().parents[2]

LIST_FILE = ROOT / "src" / "walkcroc" / "kernel" / "generic_localparts.txt"
SEEDS = {"acme-vendor.com"}


def _entries() -> list[str]:
    out = []
    for line in LIST_FILE.read_text(encoding="utf-8").splitlines():
        w = line.strip().lower()
        if w and not w.startswith("#"):
            out.append(w)
    return out


def test_list_is_substantial_and_unique() -> None:
    entries = _entries()
    assert len(entries) >= 100, f"only {len(entries)} generic entries"
    assert len(entries) == len(set(entries)), "duplicate entries in generic list"
    for e in entries:
        assert e == e.lower(), e
        assert "@" not in e, e
        assert " " not in e, e
    # the loaded runtime set must contain the whole file list
    assert set(entries) <= set(GENERIC_LOCALPARTS)


def test_every_listed_localpart_is_rejected_as_generic() -> None:
    bad = []
    for e in _entries():
        addr = f"{e}@acme-vendor.com"
        if _classify(addr, "acme-vendor.com") != "generic":
            bad.append(f"{e}: {_classify(addr, 'acme-vendor.com')}")
        if reclassify(addr, SEEDS) != "generic":
            bad.append(f"{e} (reclassify): {reclassify(addr, SEEDS)}")
    assert not bad, "listed generics not rejected: " + "; ".join(bad)


def test_named_person_controls_are_not_generic() -> None:
    for addr, want in [
        ("sneha@acme-vendor.com", "personal"),
        ("jane.doe@acme-vendor.com", "personal"),
        ("maria.lopez@acme-vendor.com", "personal"),
        ("sneha@gmail.com", "personal_freemail"),
    ]:
        assert _classify(addr, "acme-vendor.com") == want, addr
        assert reclassify(addr, SEEDS) != "generic", addr
