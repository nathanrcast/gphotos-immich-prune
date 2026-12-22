# GX-22: Userscript — the trash log never loses an entry

**Status:** DONE (live checks pending maintainer) · **Wave:** 0 · **Depends on:** GX-02 · **Size:** S · **Risk:** H

## Goal
Every item the script may have moved to Trash appears in the trash log, whatever goes wrong. The log is the only record of what to restore.

## Context
Found in the GX-02 review, reproduced with fakes or in a headless browser:
- **Lost response.** Google may process a trash call whose reply never arrives. If the run then stops or gives up, nothing is logged.
- **Overwritten entry.** The log is keyed by `mediaKey`. With the same plan open in two tabs, the second tab's `skipped` replaces the first tab's `trashed`.
- **Failed log write.** If saving the batch fails (disk full), the write error hides the original one, and the user isn't told that items were trashed but not logged.
- **Reset gap.** `trashlog` is cleared last, about 0.1 s after the first store in a large library. An entry that another tab writes in that gap is lost, and a failed clear leaves the database without its owner.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js`, `tests/js/fakes/`, `README.md`, `AGENTS.md`, `docs/tickets/GX-08-google-client.md` and `GX-13-trash-flow.md` (only if a finding changes them)

## Tasks
1. When a trash call ends without a clear answer (network error, timeout, 5xx, unreadable reply), log its items as `unknown` before anything else happens. A rejection (`RpcRejected`) is a clear "not done" only with code 3, 5, 7, 9 or 16; any other code is unclear too: keep `unknown`, and re-check before the per-item sends. The codes are assumed to be gRPC status codes (unverified; check live).
2. Before a trash call is sent again, by the automatic retry or a later run, re-check the items. One that does not pass stays `unknown` and is not sent. `unknown` never counts as done when a plan is loaded, and goes after all other pending items, on load and after each run.
   - Not done here: counting an item that left the library as `trashed` ("confirmed after a lost reply"). What `fDcn4b` returns for a trashed item has never been observed, so nothing can prove it yet. Needs a live look first.
3. A `trashed` entry is never replaced by `skipped`, `failed` or `unknown`. Read and write in one transaction.
4. If the log can't be saved: keep the original error visible, say "N items were trashed but not logged", offer those entries as a download at once, and stop the run.
5. Reset uses one transaction over all stores: abort if the log grew, clear, write `account` back.
6. README: the `unknown` status, and what to do about it (look in Google Photos → Trash).

## Guards
- an unanswered call is logged as `unknown`
- no blind second send
- `trashed` is final
- a failed log write stops the run
- reset aborts if the log grew

## Acceptance
- [x] For a reply lost at each attempt, then Stop: every item sent is in the log.
- [x] Two tabs with the same plan: no `trashed` entry is lost.
- [x] A failed log write leaves a downloaded file with the missing entries.
- [x] v0.4 and v0.5 logs load unchanged.

## Do not
Change what gets trashed, batch size, pacing, or the RPC payload.

## Verify
The gate. The reviewer repeats the reproductions in a headless browser.
