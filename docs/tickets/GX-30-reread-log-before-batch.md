# GX-30: Userscript — don't send what another tab has trashed

**Status:** DONE · **Wave:** 0 · **Depends on:** GX-22, GX-28 · **Size:** S · **Risk:** H

## Goal
An item logged `trashed` is not sent again, also by a tab that loaded its plan earlier.

## Context
Found in review. `pending` is fixed when the plan is loaded. With the same plan in two tabs, one tab can send an item again after the other trashed it, if it still passes the re-check. An item restored from Trash in between would be trashed again.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js`, `README.md`, `AGENTS.md`

## Tasks
1. Re-read the trash log before each batch and leave out items now logged `trashed`; log how many.
2. Change the test "a second tab sending again never downgrades a trashed entry", which expects the send today, and keep its no-downgrade check.

Another tab can still trash an item between this read and the sends of the same batch, which include its retries (up to six attempts with backoff).

## Guards
- an item another tab logged `trashed` after the load is not sent
- the log is read again for every batch, not only at Start
- a failed read of the log stops the run before the next send

## Acceptance
- [x] Each guard, removed on its own, fails a test.

## Do not
Change the re-check rules, batch size or payloads.

## Verify
The gate.
