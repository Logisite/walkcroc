# 32: Camoucat dependency declaration and browser provisioning

**What to build:** The browser engine is renamed upstream: Camoufox became Camoucat in December 2026 (Mozilla C&D over the name; old `camoufox` PyPI wrapper still works, installs camoucat, and re-exports the launcher with a warning). Today walkcroc does not declare the browser package at all: it was installed by hand on the VM (camoufox 0.5.9) instead of through uv, so a fresh `uv sync` machine has no browser lane. Declare the package through uv (`uv add`, locked in uv.lock; prefer the new `camoucat` name, keep `import camoufox` working via the compat wrapper or a dual-import shim), and make init honest: check for the browser binary at daemon start, run the library's fetch (`python -m camoucat fetch` / `camoufox fetch`) when missing with a structured event, and never assume a manually-provisioned ~/.cache. The library itself downloads the paired browser build on first launch when missing; init-time fetch turns that slow surprise into a logged, bounded provisioning step.

**Blocked by:** none

**Status:** done

- [x] `camoucat` (or camoufox compat) declared in pyproject + locked via uv; fresh-venv `uv sync --frozen` provides the browser package
- [x] Browser import prefers camoucat, falls back to camoufox; pool opens via the new launcher name
- [x] Daemon init verifies the browser binary and fetches it when missing, with a structured event (no silent first-launch download inside a worker)
- [ ] VM fleet restarts clean on the declared dependency; browser queue drains (queue length trending down in watch)

**Note:** the VM fleet leg is a deployment check; the browser queue drain also depends on the scheduling order tracked in 37.
