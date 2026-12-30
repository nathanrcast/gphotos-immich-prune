# GX-28: Userscript — let a later plan retry skipped and failed items

**Status:** DONE (live checks pending maintainer) · **Wave:** 0 · **Depends on:** GX-22, GX-23 · **Size:** S · **Risk:** H

## Goal
An item the live re-check skipped, or Google refused, can be trashed from a later plan once the reason is gone.

## Context
Found in review. When a plan loads, every log entry that isn't `unknown` counts as done, so `skipped` and `failed` items are dropped from all later plans too. Example: a photo in a shared album is skipped, you take it out of the album, export and match again, and it is still left out without a message.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js`, `AGENTS.md`

## Tasks
1. Only `trashed` counts as done for good.
2. `skipped` and `failed` count as done only for a plan created before that entry was written.
3. Retried items go through the same re-check. Order: new items, then `skipped` and `failed`, then `unknown`.
4. On load, log how many items are being retried, and why they were left out before.

## Guards
- a `trashed` item is never sent again
- a `skipped` or `failed` item isn't retried within the same plan
- a retried item is re-checked before it is sent

## Acceptance
- [ ] The example above ends with the photo in Google Trash. (pending maintainer)
- [x] Each guard, removed on its own, fails a test.

## Do not
Change the re-check rules, batch size or payloads.

## Verify
The gate.
