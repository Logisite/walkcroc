# 15: Selectolax extraction

**What to build:** Switch page parsing in the extract module from BeautifulSoup/lxml to Selectolax behind the same extraction interface. Emails (including mailto and obfuscated addresses), links with priority classification, and titles must come out identical on the fixture corpus; the change is justified by a measured before/after parsing speed comparison recorded in the commit description, with BeautifulSoup retained nowhere in the hot path.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] Extraction results (emails, links, title, text length heuristics) match the previous parser on the fixture corpus
- [x] Parsing speed measured before/after on the same corpus and recorded; js-empty detection behaviour unchanged
- [x] Acceptance harness HTTP and browser legs green
