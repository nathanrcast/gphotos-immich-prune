# GX-15: Copy non-shared albums

**Status:** TODO · **Wave:** 4 · **Depends on:** GX-14 · **Size:** M · **Risk:** H

## Goal
Recreate one person's non-shared Google albums in their Immich account from the app.

## Files
`extension/lib/albums.js`, `extension/ui/albums.js`, `tests/js/albums.test.js`, `tests/vectors/albums*.json`, `tests/test_albums.py`, `README.md`

## Tasks
1. Port the userscript's Export albums (list, read, incomplete flag, resume) into the person's database.
2. Port `albums.py`: `match_item`, `build`, `apply` and the skip reasons. Share vectors between Python and JS, as in GX-06.
3. Dry run first: table of create, add or skip, with counts of found, ambiguous and missing. Apply all, or only chosen albums.
4. Re-read each existing album just before its first add and skip it if it is now shared; the CLI checks only once per run. Save the album mapping before adding any asset. Never retry an album creation blindly: look for the album first.
5. Check the album permissions before starting.
6. Items missing from Immich feed the backfill list (GX-18).

## Guards
- shared Google album, or one with a link → left out
- an existing **shared** Immich album, found by title or by the saved mapping → never filled
- only assets owned by the person
- `match_item` results never reach `match.js` or a trash plan

## Acceptance
- [ ] Applying twice adds nothing the second time.
- [ ] Interrupted after creation and before adding: the re-run fills the same album.
- [ ] Vectors agree in both languages.
- [ ] **[HUMAN]** One real album for each of two people.

## Do not
Remove, rename or share anything in Immich.

## Verify
The gate and the E2E run.
