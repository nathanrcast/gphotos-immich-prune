# GX-01: Bind the Immich index to its owner

**Status:** DONE (live count check pending maintainer) · **Wave:** 0 · **Depends on:** PR #6 merged · **Size:** M · **Risk:** H

## Goal
The CLI only ever matches against assets owned by the Immich user whose key built the index, and never reuses an index that belongs to someone else.

## Context
- `POST /api/search/metadata` returns the key user's assets **plus** those of every partner set to show in their timeline. Each asset carries `ownerId`; `store.add_asset` drops it. So a partner's copy can justify a trash, and `albums --apply` can add a partner's asset to your album.
- `cli._ensure_index` reuses `.cache/prune.db` for `--max-index-age` hours without looking at which key or server built it.
- `GET /api/users/me` returns the key's user and needs `user.read`.

## Files
`gphotos_immich_prune/{store,immich,cli,report}.py`, `tests/test_match.py`, `tests/test_index_owner.py` (new), `README.md`, `AGENTS.md`

## Tasks
1. `immich.whoami(url, key)` → `(id, name)` from `/api/users/me`, using `_request(..., perm="user.read")`. Don't store or print the email.
2. `store`: add `owner_id` to the `immich` table and a schema version (`PRAGMA user_version`). On an older cache, drop and recreate **only** the `immich` table and clear `immich_indexed_at`; keep `album_map` and `decisions`.
3. `refresh_index`: call `whoami` first. Skip assets whose `ownerId` differs or is missing, and log how many. If every asset on the first page lacks `ownerId`, raise. Rows not kept in this run are deleted, including rows for skipped assets, so track kept ids separately from the ids used for repeat-page detection.
4. Store `immich_server` (normalised URL), `immich_user_id` and `immich_user_name` in `meta`, in the same transaction as the rows.
5. `_ensure_index`: when `IMMICH_URL` and `IMMICH_API_KEY` are set, compare server and `whoami` with `meta`. Any difference → full refresh, with the reason printed. When they are not set, a fresh index may still be reused offline; print whose it is.
6. `plan.json` and `download-plan.json` gain `"immich": {"userId", "userName"}`. The version stays 1.
7. README: `user.read` in every place that lists permissions. AGENTS: invariants 2 and 3 of `extension_plan.md`.

## Guards
- `ownerId` differs → not indexed
- `ownerId` missing → not indexed
- other user or server than `meta` → no reuse
- `/users/me` refused → error, no plan written

## Acceptance
- [x] A partner-owned asset that would match is reported `unmatched`.
- [x] Building the index as Bob and then running `match` with Alice's key inside the age limit re-indexes; no Bob row survives.
- [x] A key without `user.read` gives an error that names the permission, and no plan is written.
- [x] `albums` never proposes an asset owned by someone else.
- [x] A cache made by the previous version is rebuilt once, and its `album_map` is intact.

## Do not
- Add profiles or flags (GX-03).
- Fall back to matching without the owner check.

## Verify
The gate. Then, with a real key: `index`, and compare the count with the number of photos and videos Immich shows for that user.
