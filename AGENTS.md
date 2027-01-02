# gphotos-immich-prune — agent notes

Trash Google Photos items that Immich provably already has. Browser userscript (export + trash) plus a stdlib-only Python matcher (dry run). Spec: `docs/design.md`. Family/extension plan: `docs/extension_plan.md`; tickets and status: `docs/tickets/README.md`; review process: `docs/workflow.md`.

Lab Immich URL/key and live-library run context live in the gitignored `CLAUDE.local.md` — read it before index/match against the real library.

## Commands

The gate (run all before every commit):

```
python3 -m unittest discover -s tests
node --check userscript/gphotos-immich-prune.user.js
node --test "tests/js/**/*.test.js"
```

CI (`.github/workflows/ci.yml`) runs the gate on every PR and on pushes to `main`.

CLI: `python3 -m gphotos_immich_prune {index,match,missing,albums,report,profiles check}` (needs `IMMICH_URL`, `IMMICH_API_KEY` for index/match/albums, or `--profile` and that profile's key variable).

## Layout

- `userscript/gphotos-immich-prune.user.js` — single file, no build. Probe / Export / Export albums / Trash from plan / Download from plan.
- `gphotos_immich_prune/` — `store.py` (sqlite), `immich.py` (paging), `match.py` (decision rules), `albums.py` (album copy), `profiles.py` (`profiles.ini`, `profiles check`), `report.py`, `cli.py`.
- `tests/test_match.py` — keep rules and match tiers. `tests/test_albums.py` — album targets and matching. `tests/test_index_owner.py` — index ownership, binding and cache upgrade. `tests/js/` — userscript in `node:vm` with fake IndexedDB and DOM (`fakes/`), no npm packages. `tests/test_profiles.py` — profiles, `accept_from`, key isolation and redirects.
- `docs/design.md` — approved design. `THIRD_PARTY_NOTICES` — GPTK MIT notice.

## Invariants

- Default is KEEP. Trash needs a positive match; any unknown (album info, owner, filename, dims, duration) keeps.
- Shared-album index: membership is exported as unknown unless every source was read in full (every entry has a mediaKey, every album item a dedupKey, every listed shared or linked album a numeric item count reached by distinct items). A link to an album that is not listed has no count, so a short read of it can't be noticed. A failed index, or one without `startedAt` (v0.7), is never reused. Only code 3 or 5 on the first page says a shared link is not an album. State and keys are replaced, and read for the export, in one transaction; a save into an index another tab replaced stops the run.
- A library listing never removes a record: each one is a `many_to_one` claim.
- A trash plan's age is checked at load, at Start and before each batch; one typed count confirms one run.
- `many_to_one` counts claimants, not `trash` rows: every loaded record, in scope or not, claims in the own and each accepted index (`match._claims`), and any contested claim keeps. A new keep rule must not drop a claim, or a sibling becomes `trash`.
- A matching record claims the asset chosen for it and the nearest one(s), not every asset in the 2 s window: that would keep whole same-name bursts. A record that matches nothing claims every asset its name and time allow.
- Index binding: no match against an index whose server or user differs from the current `IMMICH_URL` / key. If `/api/users/me` can't be read, refuse; never guess. Only one of the two variables set is an error; with neither, a fresh index is reused offline and its owner printed. Lookups run inside one read transaction per index that re-checks the binding (`cli._reading_all`).
- Profiles: a profile's URL and key only ever travel together (never `IMMICH_URL` / `IMMICH_API_KEY`), its index stays with the Immich user of its first refresh, and `--db` can't redirect it. Messages never repeat a `profiles.ini` value that could be a pasted key.
- A profile's cache stays next to `profiles.ini` and is also pinned to the Google account of the first accepted export. Two profiles on one Immich user (compared by user id, not server) are refused unless `same_immich_as` links them, directly or through other profiles; linked profiles that resolve to different users are refused too (`profiles.check_shared_user`). It compares the keys read in the run with what other caches are bound to. While the profile is unbound (for `missing`, also an accepted account's cache), `match`, `missing`, `albums` and `index` read every set key before binding or writing; afterwards `match` reads all, `missing` own and accepted, `albums` and `index` own only. An unreadable cache of an unrelated profile is a note, except while the profile is unbound and that profile's key told nothing.
- Without `--profile`, `match`, `missing` and `albums` refuse an export whose Google account `./profiles.ini` lists, and refuse an unparsable one (`cli._refuse_profiled`).
- Another account's copy counts only through `accept_from`, only after the person's own index gave one of `match.OTHER_ACCOUNT_REASONS` (after an ambiguous tolerance or a video for a record without duration, only an exact checksum match: `match._doubtful`), so policy keeps never reach it (their claims in an accepted index only add keeps). A non-accepted copy is at most `other_account` (keep). In `missing`, an accepted account counts only through `match.holds_copy`, never `in_immich`.
- HTTP redirects are refused (`immich._OPENER`): `urllib` would resend `x-api-key` to the new address.
- Own assets only: an asset not owned by the indexed user (partner sharing, or no `ownerId`) never enters the index.
- Never permanent delete, never empty Trash. The only write RPC is `XwAOJf` with action 1 (move to Trash).
- Read-only everywhere except the userscript's "Start trash" and the CLI's `albums --apply`. "Download from plan" only requests zips (`yCLA7` token, `dnv2s` poll; ported from GPTK, unverified live) and never calls `XwAOJf`.
- `albums --apply` is additive only: create an album, add assets. Never remove, rename or share, and never fill an existing Immich album that is shared (it would expose private photos). Only non-shared Google albums, for now.
- `albums.match_item` is looser than `match.decide_one` (accepts degraded and near-date copies). Never use it to decide trash.
- A download plan lists exactly what Immich lacks, so it must never load as a trash plan: items live under `downloads` (never `items`) with `"kind": "download"`; trash plans carry `"kind": "trash"` and `loadPlan` refuses any other kind.
- `loadPlan` refuses a trash plan without `immich.userId`. Names from a plan (`immich.userName`, `owner`) are shown as text only.
- Trash log: every item sent is in it. Entries are saved as `unknown` before the send and taken back only on a clear "not done" (rejection with code 3, 5, 7, 9 or 16, 429, refused session, Stop or account change before sending). `trashed` is final and `unknown` gives way only to `trashed`; both are decided inside one readwrite transaction. `XwAOJf` is never repeated without a fresh re-check unless the answer was a clear "not done". A failed log write stops the run. `unknown` never counts as done, and goes after all other pending items.
- Only `trashed` is done for good. `skipped` and `failed` are retried (after new items, same re-check) only by a plan created after both the entry and the plan that wrote it (`planMs`); an unreadable status or time stays done.
- The trash log is read again before each batch, and items it holds as `trashed` are not sent; a failed read stops the run. Another tab can still trash an item between that read and the batch's sends, its retries included.
- Account pinning: no Google call is sent when the tab's account differs from the one the job started with.
- Userscript state is one IndexedDB per Google account. A job keeps the store it opened; records are never moved or copied between databases. The v0.4 database (`gphotos-immich-prune`) is used only for the account in its `meta.account`, and is never upgraded.
- The shipped userscript has no test hook; the test appends its own.
- Python stays stdlib-only, Python >= 3.10. The Immich key is never printed or logged.
- PUBLIC repo: no LAN IPs, private hostnames, filesystem paths, usernames or real filenames in tracked files or commits. Example Immich URL: `http://immich.local:2283`. Run the grep in Review focus before committing.

## Traps

`docs/traps.md` holds the observed Google and Immich behaviour, its unverified parts, and settled decisions. Read it before changing the userscript's Google calls, the matcher or the album copy. New traps go there. The ones that lose photos if missed:

- Trashed items drop out of Google album listings: export albums before trashing.
- What `fDcn4b` returns for an item already in Trash has never been observed. Nothing may infer `trashed` from it.
- Camera filenames repeat across years; filename alone never matches.

## Review focus

- Every path in `match.decide_one` that can return `trash`; each must have a test.
- Trash path in the userscript: re-check, 25-item cap, typed-count confirm, plan age/account checks.
- Leaks: `git grep --untracked -nE '192[.]168|anathema[s]it|[/]mnt[/]nas|[/]home[/]'` must be empty (skips gitignored files, works in worktrees).
