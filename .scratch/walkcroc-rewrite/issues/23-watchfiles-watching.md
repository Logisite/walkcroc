# 23: Watchfiles for config and spec watching

**What to build:** Replace hand-rolled mtime polling in the config watcher and the spec registry watcher with watchfiles (Rust notify backend): native filesystem events on Linux/macOS/Windows, batched change notifications, near-zero idle CPU. Debounce semantics stay (stable-mtime window before parsing); last-good retention and structured reload events are unchanged. Fallback to polling remains if the watcher backend is unavailable.

**Blocked by:** 14

**Status:** done

- [x] Config and spec watchers driven by watchfiles events with the same debounce and last-good behaviour
- [x] Torn-write drill still passes (half-written file never flickers live config)
- [x] Idle CPU of watching measured negligible vs polling baseline
