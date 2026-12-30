# GX-27: Userscript — list a finished scope again after a week

**Status:** DONE (live checks pending maintainer) · **Wave:** 0 · **Depends on:** GX-25 · **Size:** S · **Risk:** H

## Goal
A second Export of the same date range includes photos added since the first.

## Context
Found in review. `runListing` returns early once a scope is done, however old that listing is, so later photos never reach the inventory. The result is only an incomplete plan.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js`, `README.md`

## Tasks
1. Save when a listing started. If that is more than 7 days ago or unknown, list the scope again from the top, also when the listing is unfinished.
2. Listing again adds new items, keeps the details already read and never removes a record. Every record is a `many_to_one` claim in `match`, so one dropped by a repeat that ended early, or for an item since trashed, could turn a kept sibling into `trash`; an extra record only adds keeps. What the live re-check does with an item already in Trash is not known (GX-26).
3. Log which of the two happened.

## Guards
- a listing started more than 7 days ago, or without a start time, begins again; a younger one is reused or resumed
- a repeat that ends early, comes back empty or misses an item removes no record

## Acceptance
- [ ] A photo added after the first Export appears in one made 8 days later. (pending maintainer)
- [x] Each guard, removed on its own, fails a test.

## Verify
The gate.
