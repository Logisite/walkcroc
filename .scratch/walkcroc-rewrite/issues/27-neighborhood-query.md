# 27: Neighborhood query (graph inspection without raw SQLite)

**What to build:** A first-class way to inspect what the graph knows about an address, company, or domain without opening the SQLite files: `walkcroc neighbors <label>` (and `GET /api/neighbors?label=&kind=`) returning the node, its props, inbound/outbound neighbours grouped by relation, and found_on provenance. Maintenance and operator checks go through this surface only; direct SQLite reads against the running WAL stores are for backups and migrations, never for questions.

**Blocked by:** 13, 18

**Status:** done

- [x] `walkcroc neighbors <label>` renders node + neighbours + provenance as JSON through the API, no database access in the client
- [x] Kernel graph method backs it (kind-filtered lookup, both edge directions, bounded output)
- [x] Classification coverage visible in watch/stats: email kind distribution including unclassified count, so empty-props deposits are obvious without SQL
- [x] HN/account-only emails show their account neighbourhood (no dangling leads)
