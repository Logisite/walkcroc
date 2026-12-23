"""Contract gate: every AGENTS.md rule is checked or explicitly reviewed.

AGENTS.md is the agent contract, but prose only binds a careful reader.
The inventory in contract_rules.toml maps every top-level rule to either
a mechanical check (contract_checks.CHECKS) or the explicit "review"
disposition. A rule added to AGENTS.md without an inventory entry fails
the gate, and so does an inventory entry whose rule no longer exists.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

from contract_checks import CHECKS

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "AGENTS.md"
RULES = ROOT / "scripts" / "contract_rules.toml"


def _normalise(parts: list[str]) -> str:
    return " ".join(" ".join(parts).split())


def bullets(text: str) -> list[str]:
    """Top-level rule bullets, continuation lines joined, fences skipped."""
    found: list[str] = []
    current: list[str] = []
    fenced = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
        if fenced:
            continue
        if line.startswith("- "):
            if current:
                found.append(_normalise(current))
            current = [line[2:]]
        elif current and line.startswith(("  ", "\t")) and line.strip():
            current.append(line.strip())
        elif current:
            found.append(_normalise(current))
            current = []
    if current:
        found.append(_normalise(current))
    return found


def load_rules() -> dict[str, str]:
    data = tomllib.loads(RULES.read_text(encoding="utf-8"))
    return {
        str(entry["text"]): str(entry.get("check", "review"))
        for entry in data.get("rule", [])
    }


def _report_orphans(found: list[str], rules: dict[str, str]) -> int:
    problems = 0
    seen = set(found)
    for text in found:
        if text not in rules:
            sys.stdout.write(f"uninventoried rule: {text[:160]}\n")
            problems += 1
    for text in rules:
        if text not in seen:
            sys.stdout.write(f"stale inventory entry: {text[:160]}\n")
            problems += 1
    return problems


def _run_checks(rules: dict[str, str]) -> tuple[int, int]:
    problems = 0
    checked = 0
    for text, check in sorted(rules.items()):
        if check == "review":
            continue
        found = CHECKS.get(check)
        if found is None:
            sys.stdout.write(f"unknown check {check!r} for: {text[:120]}\n")
            problems += 1
            continue
        checked += 1
        for violation in found():
            sys.stdout.write(f"[{check}] {violation}\n")
            problems += 1
    return problems, checked


def main() -> int:
    rules = load_rules()
    found = bullets(AGENTS.read_text(encoding="utf-8"))
    problems = _report_orphans(found, rules)
    check_problems, checked = _run_checks(rules)
    problems += check_problems
    sys.stdout.write(
        f"contract: {len(found)} rules, {checked} checked, "
        f"{len(rules) - checked} review\n"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
