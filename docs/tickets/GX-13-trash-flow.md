# GX-13: Trash flow and its gates

**Status:** TODO · **Wave:** 3 · **Depends on:** GX-10, GX-11, GX-12 · **Size:** M · **Risk:** H · **Maintainer OK before merge**

## Goal
Move reviewed items to Google Trash for one person, with every check of the userscript plus a live check on the Immich side.

## Files
`extension/lib/{plan,trash,selfcheck}.js`, `extension/ui/trash.js`, `tests/js/{plan,trash,selfcheck}.test.js`, `tests/e2e/matrix/`, `README.md`, `AGENTS.md`

## Order of checks
1. **Self-check, read-only, before every run:** list a page, batch info, item info, and the userscript Probe's shared-album test. Any failure, or a `recheckSeesShared` that isn't true, blocks trashing.
2. **Plan:** same person, same Google account, same Immich server and user, options unchanged, inventory and index newer than the plan limits (7 days for the plan, 6 h for the index).
3. **Advice, acknowledged not enforced:** albums not copied yet; N items exist only in Google; a partner may rely on this library; phone copies are removed where Google backup is on.
4. **Pilot:** the first run for a person is capped at 10.
5. **Typed count**, next to the person's name and Google address.
6. **Per batch, at most 25:** the userscript's `recheck` (key, name, owner, shared albums), then `getAsset` for the matched Immich asset. It must exist, not be trashed or offline, belong to the expected user, and have the indexed checksum. For an accepted copy, use that person's key; if the key isn't available, skip the item.
7. **Log** every item. Items are saved as `unknown` **before** the send (GX-22, GX-08), and end as trashed, skipped with a reason, or unknown, before the next batch.

## Guards
Each check in 1, 2, 5 and 6; the pilot cap; shared-album items never in a plan.

## Acceptance
- [ ] Matrix rows 5, 9 and the trash half of 10 completed in the harness.
- [ ] The Immich copy disappears between match and trash: the item is skipped.
- [ ] A lost response is logged as unknown, and the next run checks before trying again.
- [ ] Stop between batches leaves the log equal to what the fake Google received.
- [ ] The fake Google received no write other than `XwAOJf` with action 1.
- [ ] The trash log exports per person in the userscript's format.

## Do not
Add "trash for everyone", a way to skip the self-check, or any use of shared-album data other than to keep.

## Verify
The gate and the full matrix. The reviewer repeats the guard check on this ticket even if the implementer reports it.
