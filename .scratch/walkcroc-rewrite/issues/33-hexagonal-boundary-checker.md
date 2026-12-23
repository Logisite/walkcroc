# 33: Static hexagonal boundary checker

**What to build:** Hexagonal laws enforced by a static checker in the gate, not by review vigilance. `tests/test_architecture.py` parses every module under `src/walkcroc` with AST and enforces the dependency table from AGENTS: kernel imports nothing outward (no slices/daemon/cli/bootstrap/migrations); slices never import siblings (only `slices/registry` is the registration table and may); daemon may import kernel, bootstrap, and slices only through their public package surface (`walkcroc.slices.<name>`, never submodules); cli may import daemon and kernel, never slices or bootstrap; migrations touch only kernel schema models. Violations fail with file:line and the offending import, exceptions are named in the rule table with a reason, never silent.

**Blocked by:** none

**Status:** done

- [x] AST checker covers kernel, slices, daemon, cli, migrations layers with a rule table
- [x] Daemon/browser imports go through slice public surfaces (browser_walk exports browser_ready, fetch_browser_command, deep_walk, pool worker, BrowserLike)
- [x] Checker runs in the normal gate (pytest) and fails on a synthetic violation
