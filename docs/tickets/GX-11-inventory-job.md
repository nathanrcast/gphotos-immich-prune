# GX-11: Job runner and Google inventory

**Status:** TODO · **Wave:** 3 · **Depends on:** GX-08, GX-09 · **Size:** M · **Risk:** –

## Goal
Read one person's Google library into their own database, resumable at any point, one job at a time.

## Files
`extension/lib/{jobs,inventory}.js`, `tests/js/{jobs,inventory}.test.js`, `tests/e2e/matrix/`

## Interface (GX-12 builds on this)
```js
jobs.run(name, profileId, fn)    jobs.stop()    jobs.current() → { name, profileId, status, done, total } | null
jobs.on('change' | 'log', cb)
inventory.job(profileId, scope)      inventory.records(profileId, scope)      inventory.exportJson(profileId, scope)
```

## Tasks
1. `jobs.run` takes a `navigator.locks` lock across all profiles and app tabs. A second start is refused and names the running job and person.
2. Port `runListing`, `runShared` and `runInfo` from the userscript, including the year and date-range scope, the one-hour shared-index reuse, and the per-item fallback when batch info lacks names.
3. Save the cursor in the same transaction as the page it belongs to.
4. If any shared album can't be read, membership for that run is **unknown** for every item, as today.
5. `exportJson` writes the userscript's `google-inventory` format, so the Python CLI can check the same data (needed by GX-14).
6. Stop, app-tab close, Google-tab close and sleep all end in a resumable state.

## Guards
- shared-index failure → `inSharedAlbum: null`, never `false`
- unknown ownership stays `null`
- the lock

## Acceptance
- [ ] Interrupted at every page boundary in the harness, the result equals an uninterrupted run: no gaps, no duplicates.
- [ ] Matrix row 7 completed; row 8 for inventories.
- [ ] The exported JSON loads in `python3 -m gphotos_immich_prune match`.

## Do not
Write UI.

## Verify
The gate and the E2E run.
