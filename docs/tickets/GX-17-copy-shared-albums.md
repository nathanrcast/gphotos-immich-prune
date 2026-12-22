# GX-17: Copy shared albums to the family's Immich accounts

**Status:** TODO · **Wave:** 4 · **Depends on:** GX-15, GX-16 · **Size:** L · **Risk:** H · **Maintainer OK before merge**

## Goal
A Google album shared within the family becomes one Immich album that the same family members can open, with each person's photos added from their own account.

## Files
`extension/lib/shared-albums.js`, `extension/ui/shared-albums.js`, `tests/js/shared-albums.test.js`, `tests/e2e/matrix/`, `README.md`, `AGENTS.md`

## Tasks
1. **People:** list the Google members found across all albums; the user maps each to a person or marks them "not family". Nothing is mapped automatically by name. Saved in `gip-main`.
2. **One album, once:** group the same album seen from several accounts, using the key or fallback that GX-16 confirmed. If the grouping isn't certain, ask.
3. **Owner:** the album owner's person creates the Immich album. If the owner isn't family, the user picks who does.
4. **Preview, per album:** title, item count per person, items from outsiders, items missing in Immich, and **exactly who will gain access**. Members who are not mapped are listed as "will not have access".
5. **Confirm per album.** No "apply all" until one album has been applied.
6. **Apply:** create with the owner's key; add mapped members with `PUT /api/albums/{id}/users`, role `editor`; then each person adds only their own assets, with their own key. A person whose key isn't loaded is left as a pending step.
7. Only people on the same Immich server can share an album. Others are skipped, with the reason.
8. Outsiders' photos are listed. Downloading them into the owner's account is a separate, off-by-default choice that feeds GX-18.
9. An existing Immich album with the same title is never reused, unless the mapping says this tool created it.

## Guards
- only mapped people are ever added
- no shared links are created
- a non-shared Google album can't enter this flow
- each asset is added with its owner's key
- nothing in this module can reach `trash`, and its data can't clear `inSharedAlbum`

## Acceptance
- [ ] Matrix row 10 completed.
- [ ] Applying twice changes nothing. Interrupted at each step, a re-run completes it without a second album.
- [ ] An outsider in the album never appears in any Immich call.
- [ ] `trash.js` and `plan.js` don't import this module, checked by a test.
- [ ] AGENTS: invariants 5 and 6 of `extension_plan.md`, and the album rules there updated.
- [ ] **[HUMAN]** One real album with two family members: both can open it, each sees the other's photos, and Google is unchanged.

## Do not
Trash shared items, email or invite anyone, or turn on partner sharing.

## Verify
The gate and the full matrix.
