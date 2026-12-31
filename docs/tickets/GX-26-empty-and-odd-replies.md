# GX-26: Probe what Google sends for empty albums and edited photos [HUMAN]

**Status:** TODO · **Wave:** 0 · **Depends on:** GX-25 · **Size:** S · **Risk:** H

## Goal
Replace four guesses about Google's replies with observed facts. All four decide whether a photo may be trashed.

## Context
Found in review; none can be settled offline.
- **Empty albums reply.** The userscript can't tell "this account has no albums or links" from a reply in a changed format. An odd reply still counts as "no shared albums".
- **Counts.** GX-25 needs a numeric item count for each shared album. If Google sends `null` for an empty one, or counts items it doesn't list, every export of that account is "unknown" and nothing can be trashed.
- **Edited photos.** If an edit keeps the original's `dedupKey`, `--exact-checksum` matches the edit to the original in Immich and trashes the edited version.
- **Trashed items.** Nobody has seen what the live re-check (`fDcn4b`) gets for an item already in Trash. If it looks normal, the item is sent again by `dedupKey`, which could reach a copy uploaded since.

## Tasks
1. Extend Probe, read-only: the shape (types and lengths, no values) of the albums and shared-links replies; the count of each shared album next to the number of items read; the `dedupKey` of one chosen photo; the `fDcn4b` reply for that photo.
2. Maintainer: run it on an account without albums, on one with an empty shared album, and on one photo before and after an edit, and in Trash.
3. Code the result: an unrecognised albums or links reply makes membership unknown; accept `null` as 0 only if seen; warn about `--exact-checksum` in the README, or refuse edited items, if the key stays the same; skip an item the re-check shows to be in Trash.

## Guards
- an unrecognised albums or links reply makes membership unknown

## Acceptance
- [ ] Each of the four answers is written in `docs/traps.md` with its date.
- [ ] The guard, removed, fails a test.

## Do not
Print titles, keys or filenames in Probe output meant for sharing. Use `--exact-checksum` on edited photos before task 2 is done.

## Verify
The gate, then one read-only Export per account.
