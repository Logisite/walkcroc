# 28: Email kind backfill and classification coverage

**What to build:** Every email node carries a `kind` prop (personal, personal_freemail, generic, placeholder, third_party, junk-filtered) assigned by the one deposit classification rule. A visible share of existing email nodes have empty props because page-edge deposits never set a kind, so lead quality (send-ready vs noise) cannot be judged from stats or export. Backfill kind for all existing email nodes through the standard reorg classification pass, make unclassified count a first-class watch/stats number (target zero), and fix the deposit path so page-edge-only deposits also stamp kind at write time.

**Blocked by:** 27 (kind distribution surface exists to verify the backfill)

**Status:** done

- [x] Backfill assigns kind to every existing email node; unclassified count reaches zero on the production copy
- [x] Page-edge deposits stamp kind at write time (no new empty-props email nodes after the backfill)
- [x] Watch/stats show kind distribution with unclassified count; regression test fails if a deposit lands without kind
