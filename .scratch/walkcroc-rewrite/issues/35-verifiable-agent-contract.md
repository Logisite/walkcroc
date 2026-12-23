# 35: Make the AGENTS.md contract verifiable

**What to build:** AGENTS.md is the agent contract, but most of its rules are prose that only a careful reader enforces: no `noqa`, no `type: ignore` without same-line justification, no TODO/FIXME, no em-dashes, no `print` in daemon paths, one-way imports, slices never importing each other, 400-line modules, kernel depending on nothing outbound, commit trailers. Turn the contract into a checked inventory: a machine-readable rule table (id, statement, check or `review`), a `scripts/contract.py` stage in the gate that runs the mechanical checks, and a gate failure whenever a rule in AGENTS.md has neither a check nor an explicit `review` marker. Adding a rule to AGENTS.md then forces a decision: encode it or mark it human-only. Reuse the module inventory and import graph from ticket 33 and the size stage from ticket 34 rather than writing a second scanner.

**Blocked by:** 33, 34

**Status:** ready-for-agent

- [ ] Every AGENTS.md rule appears in the inventory with a check id or an explicit `review` marker
- [ ] Gate fails with rule id and location when a mechanical check is violated
- [ ] Adding an unchecked, unmarked rule to AGENTS.md fails the gate
- [ ] Checks reuse the ticket 33 import graph and ticket 34 module inventory
