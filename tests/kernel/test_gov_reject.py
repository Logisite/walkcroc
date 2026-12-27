"""Government addresses are not leads: .gov mail is rejected and swept.

Covers the junk-TLD rule in kernel.scheduling end to end: the deposit
port refuses new .gov mail, and the per-cycle reorganise sweep deletes
.gov nodes that already exist in the graph.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import GOVERNMENT_DOMAINS
from walkcroc.kernel.scheduling import is_junk_email, reorganise

ROOT = Path(__file__).resolve().parents[2]
GOV_FILE = ROOT / "src" / "walkcroc" / "kernel" / "government_domains.txt"


def _entries() -> list[str]:
    out = []
    for line in GOV_FILE.read_text(encoding="utf-8").splitlines():
        w = line.strip().lower().lstrip(".")
        if w and not w.startswith("#"):
            out.append(w)
    return out


def test_every_listed_entry_rejects() -> None:
    entries = _entries()
    assert entries, "government_domains.txt is empty"
    assert set(entries) == set(GOVERNMENT_DOMAINS), "loader missed file entries"
    for entry in entries:
        host = entry if "." in entry else f"agency.{entry}"
        assert is_junk_email(f"someone@{host}"), entry


def test_gov_addresses_are_junk() -> None:
    assert is_junk_email("alexandra.boss@nist.gov")
    assert is_junk_email("tas.international@irs.gov")
    assert is_junk_email("someone@agency.example.gov")
    assert is_junk_email("someone@af.mil")
    assert not is_junk_email("erin@startup.gov.example.com")


def test_deposit_rejects_gov_and_sweep_removes_existing() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        ctx = build_context(root, {"fixture.dev"})
        assert not ctx.deposit_email(
            "alexandra.boss@nist.gov", "https://nist.gov/staff"
        )
        assert ctx.deposit_email("erin@fixture.dev", "https://fixture.dev/team")

        # A .gov node deposited before the rule existed (direct graph write).
        ctx.graph.add_edge(
            "page",
            "https://irs.gov/directory",
            "found_on",
            "email",
            "tas.international@irs.gov",
            "https://irs.gov/directory",
            dst_props={"kind": "personal"},
        )
        assert ctx.graph.node_id("email", "tas.international@irs.gov") is not None

        report = reorganise(ctx.graph, {"fixture.dev"}, root)
        assert report["removed_junk_emails"] >= 1, report

        assert ctx.graph.node_id("email", "tas.international@irs.gov") is None
        assert ctx.graph.node_id("email", "alexandra.boss@nist.gov") is None
        assert ctx.graph.emails_for_domain("nist.gov") == []
        assert ctx.graph.node_id("email", "erin@fixture.dev") is not None
        ctx.frontier.close()
        ctx.graph.close()
