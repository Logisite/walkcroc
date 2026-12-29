# 56: Wasm build of walkcroc core for Windows and browser use

**What to build:** The full Rust port (ticket 54) additionally compiled to WebAssembly (`wasm32-wasip1` or wasi-sdk): one downloadable .wasm artifact (tens of MB max) that any Windows user runs with a wasm runtime (wasmtime) with no native install, no Python, no package manager. Same CLI verbs (`serve`-equivalent host mode where WASI allows, `stats`, `emails`, `provenance`, `watch`). The point is identical fast deployment everywhere: download the artifact for your platform, run it, go. CI publishes the .wasm alongside the Linux/Windows native binaries with checksums. Parts WASI cannot host (browser driving, subprocess supervision) degrade with a structured event, never silently.

**Blocked by:** 54

**Status:** not-ready (unapproved proposal, no implementation authorized)

- [ ] `cargo build --target wasm32-wasip1` produces walkcroc-core.wasm under 20MB
- [ ] wasmtime runs `walkcroc stats`/`emails` against a fixture data dir with output identical to the native binary
- [ ] Windows smoke test: wasmtime on Windows runs the same verbs, no VC++ redistributable or Python required
- [ ] Browser demo page loads the wasm and renders today-block + graph stats from a bundled sample data dir
- [ ] Release workflow publishes .wasm + sha256 next to the native binaries
