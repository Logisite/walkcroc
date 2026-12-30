# 64: Real 2022-2024 cohort: filing-date tagging + selector

**What to build:** The deep-walk spec was named startups-2022-2024 but no year mechanism existed anywhere (name only; corrected by renaming the spec to startups-deep-walk). Make the cohort real: (1) stage_intel stores the latest Form D filing date per domain from EDGAR EFTS hits as bounded props (`formd_last_filing`, `formd_first_filing`); (2) a frontier/spec selector `funding_filed_2022_2024` (or `filed:<from>:<to>`) selects domains whose stored filing dates fall in range, untagged domains excluded honestly rather than assumed; (3) the deep-walk TOML uses that selector and may then legitimately claim the years in its name. Requires a configured EDGAR user-agent (`seeds_formd_user_agent`) or stage tagging stays empty and the selector matches nothing -- reported, never faked. Verified live via API/CLI, no new test files.

**Blocked by:** 59, 62

**Status:** ready-for-agent

- [ ] Domain props carry Form D filing dates after a stage pass with UA configured
- [ ] Selector returns only domains with filing dates inside the declared range
- [ ] Deep-walk TOML name/comment match the mechanism actually used
- [ ] With no UA configured, selector matches zero domains and doctor/watch say why
