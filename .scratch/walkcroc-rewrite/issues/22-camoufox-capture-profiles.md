# 22: Camoufox capture artefacts and profile management

**What to build:** On failure or on demand, capture rich artefacts per browser page: screenshot, rendered DOM snapshot, and console/network failure summary, stored under the out-dir and referenced from the page record (bounded size, rotated like other results files). Per-browser behaviour profiles become manageable configuration (named profiles in config: fingerprint seed, viewport, locale, humanisation seed, proxy alias) assigned round-robin or by spec, so an A/B of browsing behaviour is a config change, not a code change. Artefact capture is off by default and enabled per spec or globally.

**Blocked by:** 21

**Status:** done

- [x] Failed or stalled pages produce bounded screenshot + DOM artefacts linked from their result records
- [x] Named browser profiles from config are honoured per worker and rotatable without code changes
- [x] Capture artefacts rotate and respect the disk guard; disabled capture adds no overhead to the green path
