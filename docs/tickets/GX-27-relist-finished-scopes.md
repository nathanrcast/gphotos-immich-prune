# GX-27: Userscript — list a finished scope again after a week

**Status:** DONE (live checks pending maintainer) · **Wave:** 0 · **Depends on:** GX-25 · **Size:** S · **Risk:** –

## Goal
A second Export of the same date range includes photos added since the first.

## Context
Found in review. `runListing` returns early once a scope is done, however old that listing is, so later photos never reach the inventory. The result is only an incomplete plan: nothing wrong is trashed.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js`, `README.md`

## Tasks
1. Save when a listing finished. If that is more than 7 days ago or unknown, list the scope again.
2. Listing again keeps the details already read for items that are still there, and drops items Google no longer lists only after the new listing has finished.
3. Log which of the two happened.

## Guards
- a listing older than 7 days, or without a finish time, is repeated
- an interrupted repeat drops nothing

## Acceptance
- [ ] A photo added after the first Export appears in one made 8 days later. (pending maintainer)
- [x] Each guard, removed on its own, fails a test.

## Verify
The gate.
