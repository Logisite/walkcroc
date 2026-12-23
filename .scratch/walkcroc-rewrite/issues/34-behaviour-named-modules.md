# 34: Behaviour-named modules, mechanically enforced

**What to build:** The tree still thinks in files instead of modules. Layer-role names (`app`, `serve`, `boot`, `state`, `snapshot`, `payloads`, `server`, `version`, `models`) describe a stock Python shape rather than a responsibility, and several modules are still over the 400-line limit that AGENTS.md states as a rule (`kernel/graph/store.py`, `bootstrap/__init__.py`, `daemon/browser_fleet.py`). Rename modules after the behaviour they own, split the remaining oversized ones inside their package, and add a gate stage that fails when any module exceeds 400 lines so the limit is mechanical instead of documentation. Ticket 33's boundary checker can consume the same module inventory.

**Blocked by:** none

**Status:** ready-for-agent

- [ ] Gate stage fails on any module over 400 lines and passes on the tree
- [ ] Layer-role module names replaced with behaviour names (daemon app surface first)
- [ ] `graph/store`, `bootstrap`, `browser_fleet` split into behaviour modules under 400 lines
- [ ] AGENTS.md naming rule backed by the mechanical check
