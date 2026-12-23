# 08: Orchestrator collapse (contract step)

**What to build:** The mega loop becomes a thin registry loop: build ctx, iterate enabled slices in registry order, checkpoint after each, sum slice results into cycle stats. Old engine wiring and transitional shims are deleted. This is the contract half of the expand-contract refactor: the old form goes away only now that no caller remains.

**Blocked by:** 04, 05, 06, 07 (every slice migrated first).

**Status:** done

- [x] Full acceptance harness green on the new tree alone, no deployed-package paths involved
- [x] Cycle stats identical in shape to the deployed crawler output
- [x] No module imports another slice; wiring exists only in bootstrap and the registry
