# GX-25: Userscript — stale or partial saved state never acts as complete

**Status:** DONE · **Wave:** 0 · **Depends on:** GX-23 · **Size:** S · **Risk:** H

## Goal
Nothing the userscript saved earlier, or read only in part, counts as complete or current: not the shared-album index, a plan's age, a typed count or download progress.

## Context
Found in a review, reproduced with stubs:
- A shared album that returns fewer items than it holds, a shared link rejected for any reason, or an entry without a mediaKey still gave a "complete" index, so shared items could be exported as not shared.
- A half-built index was resumed however old it was.
- The export read the shared keys after the file info, hours later. A second tab could empty them meanwhile.
- Download progress was kept as zip numbers, so changing the zip size skipped items for good.
- The 7-day limit was checked only when the plan was loaded.
- One typed count could confirm a second run.
- An empty library page with a continuation ended the listing.
- One batch without filenames switched the account to per-item lookups until Reset.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js`, `README.md`, `AGENTS.md`

## Tasks
1. Shared index: unknown when fewer items are read than the album holds; only code 3 or 5 on the first page means "this link is not an album"; an album, link or item entry without a mediaKey means unknown.
2. A half-built index older than an hour is built again.
3. Index state and keys are read in one transaction right after indexing, and must be done. So that this holds across tabs, the old index is cleared together with writing the new state, and a tab whose index was replaced stops.
4. Download progress is a list of finished mediaKeys; items are filtered by it, then split into zips. Progress saved as zip numbers is ignored.
5. The plan age is checked at Start and before each batch.
6. The confirm box is cleared when a trash run starts.
7. An empty library page with a continuation does not finish the listing; a repeated one is an error.
8. A batch without filenames is looked up per item; the account switches to per-item mode after 3 in a row.

## Guards
- fewer items than the album's count, also through a shared link
- rejection codes other than 3 and 5, and any rejection after the first page
- link, album or item entry without a mediaKey
- half-built index older than an hour
- index replaced by another tab: clear and new state in one transaction, saves refused
- keys read before the file info; an index that is not done
- download progress by mediaKey; old zip numbers ignored
- plan age at Start; plan age before each batch
- confirm box cleared
- empty page with a continuation; repeated empty page
- one missed batch; three in a row

## Acceptance
- [x] Each guard, removed on its own, fails a test.

## Do not
Change the re-check rules, the trash payload, batch size or pacing. An entirely empty or odd albums payload is judged as before (ticketed separately).

## Verify
The gate.
