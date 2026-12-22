# GX-18: Missing list and Google zip download

**Status:** TODO · **Wave:** 5 · **Depends on:** GX-14 · **Size:** M · **Risk:** –

## Goal
Show what each person has only in Google, and fetch it as zips.

## Files
`extension/lib/{missing,download}.js`, `extension/ui/backfill.js`, `tests/js/{missing,download}.test.js`, `README.md`

## Tasks
1. Missing list per person through `inImmich`: per year with sizes; accepted accounts count as present. Not-owned items only by choice.
2. Port `chunkPlan`, `pollZip` and the queue: 500 items or the chosen size per zip, 30 s apart, resumable.
3. Start each zip from the Google tab of that person, as the userscript does with a hidden frame. No new permission.
4. Keep, per zip, the media keys and Google's file name. GX-20 uses this to recognise the file and whose it is.
5. States: requested, ready, download started, imported. "Started" isn't "finished": say so, and allow a zip to be fetched again.
6. Disk space hint before starting.

## Guards
- a download list can't be loaded or converted into a trash plan
- the account check on every call (from GX-08)

## Acceptance
- [ ] In the harness: 1,200 items make the expected zips; stop and resume requests none twice.
- [ ] The count equals `python3 -m gphotos_immich_prune missing` for the same data.
- [ ] **[HUMAN]** Pilot of one real zip. This path has never run live, so record what Google returned, without names.

## Do not
Use an extra host permission or the `downloads` permission without asking the maintainer.

## Verify
The gate and the E2E run, then the pilot zip.
