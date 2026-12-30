# GX-29: Userscript — refresh a known item's listing fields on a repeat listing

**Status:** TODO · **Wave:** 0 · **Depends on:** GX-26, GX-27, GX-28 · **Size:** S · **Risk:** H

## Goal
An item that changed in Google since it was first listed can be trashed from a later plan.

## Context
Found in review. A repeat listing leaves a known record as it is: old `dedupKey`, dimensions and other listing fields. The re-check then skips the item for `dedupKey changed` or `filename changed`, and so does every later plan, until **Reset saved progress**.

Check GX-26's result first: an edit may keep the `dedupKey`.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js`, `README.md`, `AGENTS.md`

## Tasks
1. A repeat listing overwrites the listing fields of a known record.
2. File info is kept only if the `dedupKey` is unchanged; otherwise it is read again.
3. A rename that keeps the `dedupKey` is not covered by task 2: decide how its file name is read again.

A record is still never removed. Overwritten dimensions or times move its `many_to_one` claim.

## Guards
- a changed `dedupKey` drops the old file info
- an unchanged `dedupKey` keeps it
- a repeat removes no record

## Acceptance
- [ ] An item skipped for `dedupKey changed` or `filename changed` passes the re-check after a repeat listing, a new match and a new load.
- [ ] Each guard, removed on its own, fails a test.

## Do not
Change the re-check rules.

## Verify
The gate.
