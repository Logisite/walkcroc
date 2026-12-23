# 02: Kernel expand beside the old package

**What to build:** The shared kernel modules (frontier with branch queue, graph store, extraction and classification, scheduler rules, fetcher, configuration schema and loader, paths, event logging) created in the new package with contents unchanged from the deployed package. Old import paths keep working through shims during the transition. This is the expand half of the wide refactor: nothing breaks, the new form exists beside the old.

**Blocked by:** 01 (acceptance harness pins behaviour first).

**Status:** done

- [x] Acceptance harness passes unchanged against kernel-backed paths
- [x] Deployed package behaviour identical: same deposits, branches, and failure records on the fixture
- [x] Kernel modules import clean with no slice, CLI, or daemon dependencies
