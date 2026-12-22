# GX-20: Import zips into the right Immich account

**Status:** TODO · **Wave:** 5 · **Depends on:** GX-18, GX-19 · **Size:** L · **Risk:** H · **Maintainer OK before merge**

## Goal
Upload what a person had only in Google to that person's own Immich account, with the right capture time.

## Context
- `POST /api/assets` (`asset.upload`), multipart: `assetData`, `fileCreatedAt`, `fileModifiedAt`, `filename`, `livePhotoVideoId`; header `x-immich-checksum`. 201 is created, 200 is a duplicate. Checked against the Immich v4 source.
- Older servers also required `deviceAssetId` and `deviceId`. Find out which release dropped them, and refuse to import below it.
- Google strips dates from some files. Immich then falls back to `fileCreatedAt`, so sending Google's capture time matters.

## Files
`extension/lib/import.js`, `extension/ui/import.js`, `tests/js/import.test.js`, `tests/e2e/matrix/`, `README.md`, `AGENTS.md`

## Tasks
1. The user drops zips. Match each to a person's download queue by its contents. **A zip that fits no queue, or two, is refused**; the user can't assign it to a person by hand.
2. Match each file to its Google record: SHA-1 equals `dedupKey`; else same name and size within that zip's items; else hold it.
3. Dry run: new, already there (`bulk-upload-check`), held, with sizes. Then a pilot of 10.
4. Upload one at a time with the person's key. Google's capture time goes in both date fields. After each upload, save its state.
5. Live photos: pair within the zip by record and base name, upload the video first, then the image with `livePhotoVideoId`. If the pair is incomplete, hold both.
6. Check the response: status, and that `getAsset` returns the right owner and checksum.
7. Stop on 413 and explain: a proxy or CDN may cap uploads, so use the server's address on the home network. Stop on 507 or quota errors.
8. Afterwards refresh the index and re-match, so the imported items become matches. Show how many still don't, and why.

## Guards
- zip belongs to exactly one person's queue
- upload only with that person's key, after `whoami` matches
- no date and no record → held, not uploaded
- incomplete live photo → held

## Acceptance
- [ ] Bob's zip dropped while Alice is active is offered for Bob, or refused. It never goes to Alice.
- [ ] Importing the same zip twice creates nothing the second time.
- [ ] Interrupted mid-upload, a re-run completes without duplicates.
- [ ] A file without a date shows Google's date in Immich, not today's (**[HUMAN]** on a real server).
- [ ] An imported original matches by checksum on the next run.
- [ ] **[HUMAN]** Ten real items for each of two people, in the right accounts.

## Do not
Delete or replace anything in Immich, delete the zips, or upload to an external library folder.

## Verify
The gate and the E2E run.
