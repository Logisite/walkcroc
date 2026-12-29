# 56: Wasm build of walkcroc core for Windows and browser use

**What to build:** The platform-independent core of the Rust rewrite (extraction, classification, scheduling rules, the graph/frontier logic over an in-memory or WASI filesystem) compiled to WebAssembly (`wasm32-wasip1` or wasi-sdk), runnable on Windows via wasmtime/Wasmtime Python or a browser tab with no native install. Same binary artifact, same CLI verbs (`stats`, `emails`, `provenance`, `watch` against a local data dir) working identically on Linux, Windows, and in-browser. The daemon, browser driving, and subprocess supervision stay native-only (ticket 54); wasm covers the read/assess and extraction surfaces Windows users actually need, and gives a zero-install demo/eval path. CI publishes the .wasm alongside native releases with checksums.

**Blocked by:** 54

**Status:** not-ready (unapproved proposal, no implementation authorized)

- [ ] `cargo build --target wasm32-wasip1` produces walkcroc-core.wasm under 20MB
- [ ] wasmtime runs `walkcroc stats`/`emails` against a fixture data dir with output identical to the native binary
- [ ] Windows smoke test: wasmtime on Windows runs the same verbs, no VC++ redistributable or Python required
- [ ] Browser demo page loads the wasm and renders today-block + graph stats from a bundled sample data dir
- [ ] Release workflow publishes .wasm + sha256 next to the native binaries
