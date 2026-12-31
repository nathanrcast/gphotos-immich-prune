# Ticket board

Plan: [`../extension_plan.md`](../extension_plan.md). Process and review: [`../workflow.md`](../workflow.md). Each ticket file is the source of truth for its scope; this table is the index.

**Risk H** = can trash, expose or misfile someone's photos. **[HUMAN]** = needs the maintainer on real accounts.

| Ticket | Title | Size | Risk | Depends on | Status |
|---|---|---|---|---|---|
| **Wave 0** | **Make today's tools safe for several accounts** | | | | |
| [GX-01](GX-01-bind-index-to-owner.md) | Bind the Immich index to its owner | M | H | PR #6 | DONE |
| [GX-02](GX-02-userscript-per-account-state.md) | Userscript: separate saved state per Google account | M | H | PR #6 | DONE |
| [GX-22](GX-22-trash-log-completeness.md) | Userscript: the trash log never loses an entry | S | H | 02 | DONE |
| [GX-23](GX-23-plan-owner-check.md) | Userscript: refuse plans without a verified Immich owner | S | H | 01, 22 | DONE |
| [GX-25](GX-25-userscript-stale-state.md) | Userscript: stale or partial saved state never acts as complete | S | H | 23 | DONE (PR #16) |
| [GX-03](GX-03-cli-profiles.md) | CLI profiles and `accept_from` | M | H | 01 | DONE |
| [GX-24](GX-24-matcher-fail-closed.md) | Matcher: fail closed on unknown and ambiguous matches | S | H | 01, 03 | DONE |
| [GX-04](GX-04-ci.md) | CI and PR template | S | – | – | DONE |
| [GX-26](GX-26-empty-and-odd-replies.md) | Probe empty albums, edited and trashed photos [HUMAN] | S | H | 25 | TODO |
| [GX-27](GX-27-relist-finished-scopes.md) | Userscript: list a finished scope again after a week | S | H | 25 | DONE |
| [GX-28](GX-28-retry-skipped-and-failed.md) | Userscript: let a later plan retry skipped and failed items | S | H | 22, 23 | DONE |
| [GX-29](GX-29-refresh-listing-fields.md) | Userscript: refresh listing fields on a repeat listing | S | H | 26, 27, 28 | TODO |
| [GX-30](GX-30-reread-log-before-batch.md) | Userscript: don't send what another tab has trashed | S | H | 22, 28 | DONE |
| **Wave 1** | **Go/no-go** | | | | |
| [GX-05](GX-05-skeleton-and-spike.md) | Skeleton and two-account spike [HUMAN] | M | – | 01, 02 | TODO |
| **Wave 2** | **Core modules** | | | | |
| [GX-06](GX-06-matcher-port.md) | Matcher port, shared vectors, differential fuzz | L | H | 03, 05 | TODO |
| [GX-07](GX-07-immich-client.md) | Immich client and per-owner index | M | H | 06, 09 | TODO |
| [GX-08](GX-08-google-client.md) | Google client: relay, pacing, account pinning | L | H | 05 | TODO |
| [GX-09](GX-09-profiles-and-storage.md) | Profiles, keys and storage | M | H | 05 | TODO |
| [GX-10](GX-10-mock-harness.md) | Two-account mock harness | M | – | 07, 08, 09 | TODO |
| **Wave 3** | **Stage A: check and trash** | | | | |
| [GX-11](GX-11-inventory-job.md) | Job runner and Google inventory | M | – | 08, 09 | TODO |
| [GX-12](GX-12-app-ui.md) | App UI: family dashboard, setup, review | L | – | 06, 07, 09 | TODO |
| [GX-13](GX-13-trash-flow.md) | Trash flow and its gates (maintainer OK) | M | H | 10, 11, 12 | TODO |
| [GX-14](GX-14-parity-and-pilot.md) | Real-data parity and live pilot [HUMAN] | S | H | 13 | TODO |
| **Wave 4** | **Stage B: albums** | | | | |
| [GX-15](GX-15-copy-albums.md) | Copy non-shared albums | M | H | 14 | TODO |
| [GX-16](GX-16-shared-album-probe.md) | Probe shared albums from two accounts [HUMAN] | S | – | 14 | TODO |
| [GX-17](GX-17-copy-shared-albums.md) | Copy shared albums to the family's accounts (maintainer OK) | L | H | 15, 16 | TODO |
| **Wave 5** | **Stage C: backfill and finish** | | | | |
| [GX-18](GX-18-missing-and-download.md) | Missing list and Google zip download | M | – | 14 | TODO |
| [GX-19](GX-19-zip-and-sha1.md) | Zip reader and streaming SHA-1 | M | – | 05 | TODO |
| [GX-20](GX-20-import-to-immich.md) | Import zips into the right Immich account (maintainer OK) | L | H | 18, 19 | TODO |
| [GX-21](GX-21-family-finish.md) | "What is left in Google" and the family guide | M | – | 17, 20 | TODO |
| **Wave 6** | **Publishing** — write these tickets after GX-14 | | | | |

## Running order

At most three at once. Tickets on one line touch different files.

| Wave | Order |
|---|---|
| 0 | 01 + 02 + 04 → 03 + 22 → 23 → 24 + 25 |
| 1 | 05 → maintainer's go/no-go |
| 2 | 06 + 08 + 09 → 07 → 10 |
| 3 | 11 + 12 → 13 → 14 (maintainer) |
| 4 | 15 + 16 → 17 |
| 5 | 18 + 19 → 20 → 21 |

GX-19 needs only GX-05, so it can fill a free slot from Wave 2 on.

## What the maintainer has to do

| When | What |
|---|---|
| Before Wave 0 | Merge or change PR #6 |
| GX-02, GX-05 | A browser signed in to two Google accounts; an Immich key for each person |
| GX-13, GX-17, GX-20 | Read the review and approve the merge |
| GX-14 to GX-18, GX-20 | Live checks with two people, small amounts first |
| GX-21 | Have someone new follow the guide |
