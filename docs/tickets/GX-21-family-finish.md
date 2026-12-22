# GX-21: "What is left in Google" and the family guide

**Status:** TODO · **Wave:** 5 · **Depends on:** GX-17, GX-20 · **Size:** M · **Risk:** –

## Goal
Each person can see exactly what still exists only in Google, and the family knows the safe order and when an account is really done.

## Files
`extension/lib/leftover.js`, `extension/ui/finish.js`, `tests/js/leftover.test.js`, `docs/family_guide.md` (new), `README.md`

## Tasks
1. Per person, from a **fresh** inventory and index: in Immich; only in Google; in Immich only as a smaller or uncertain copy; only in another family account; in shared albums; not owned. Each with counts, sizes and a next step.
2. The status is "Nothing found that exists only in Google" or "N items left". Never "safe to delete your account".
3. State what the tool can't see: Locked Folder, items shared only by link, descriptions, faces, comments, photo books, and other Google products on the same account.
4. `family_guide.md`, one page in plain words:
   1. Set up everyone, and check phones upload to Immich.
   2. **Everyone** backfills and copies albums.
   3. Family shared albums.
   4. Check Immich's own backup.
   5. Only then trash: a pilot, then year by year.
   6. A full Google Takeout for each account before closing it.
   7. Delete the temporary Immich keys.
5. Cover: two adults, a person with two Google accounts, a child's supervised account (use a separate browser profile if it can't be added), different Immich servers, and leaving one person on Google.

## Acceptance
- [ ] In the harness, the categories add up to the inventory total for both people.
- [ ] A stale inventory or index can't show "nothing found".
- [ ] Someone who hasn't used the tool can follow the guide (**[HUMAN]**).

## Do not
Offer any delete or account-closing action.

## Verify
The gate and the E2E run.
