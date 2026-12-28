# gphotos-immich-prune — design

## Context

Google Photos storage holds years of photos that are now also in Immich. Goal: trash from Google only the items Immich provably has, never touching items in **shared albums** or items **not owned** by the user (partner-shared / others' contributions). Must have a read-only dry run; speed is irrelevant.

Constraint that shapes the design: since 2025-03-31 the official Google Photos Library API only sees app-created items and has no delete. So the Google side runs **in the user's logged-in browser** as a userscript using Google Photos' internal `batchexecute` RPCs — the approach of the MIT-licensed Google Photos Toolkit (GPTK, xob0t, active Dec 2026). Matching logic lives in a stdlib-only Python CLI so it is testable and reviewable.

## Flow (three steps, only the last writes anything)

1. **Export (read-only, browser):** userscript on photos.google.com → `google-inventory-<name>-<year>.json` (`<name>`: the Google address before the `@`).
2. **Match (read-only, CLI):** `gphotos-immich-prune match google-inventory-<name>-<year>.json` → indexes Immich, writes `report.csv`, `summary.txt` and `plan.json` (the trash list). **This is the dry run.**
3. **Trash (browser):** userscript loads `plan.json`, re-checks each item live, moves to Google **Trash** (60-day recoverable; never empties trash), downloads `trash-log-<name>.json`.

## Scale: 2007–present, 50 GB+ (assume 30–60k items)

- **Work year by year.** Export, match and trash all take `--year`/date-range scope; each year is its own inventory, plan and log. Big years get resumed, not restarted, and you can review the report a year at a time.
- **Browser storage = IndexedDB, not localStorage.** About 60k records at roughly 400 B each will not fit in localStorage's ~5 MB limit. IndexedDB holds the records, the paging continuation token, and the per-item info cursor. A reload, a crash or a sleeping laptop resumes where it stopped. Export downloads one JSON per year, built from IndexedDB.
- **Fewest calls first.** Shared-album membership comes from listing albums (`Z5xsfc`) plus shared-album items (`snAcKc`): a few hundred calls instead of one per item. Filenames, sizes and quality come from batch info (`EWgK9e`, about 100 per call) if the probe shows it carries `fileName`. Otherwise it falls back to per-item `fDcn4b`, about 60k serial calls at ~0.5 s, 8–10 h, run overnight. Speed is acceptable, so the jitter stays.
- **Session expiry over a long run:** on an auth or token error, re-read `WIZ_global_data`. If that still fails, pause and ask you to reload the tab, then resume from the cursor. It never skips items.
- **Python side uses stdlib `sqlite3`** (`.cache/prune.db`), not in-memory JSON. Immich assets and Google items are loaded into indexed tables (lower(filename), capture date), so matching 60k×60k is cheap. The Immich index pages `search/metadata` at 1000 per page and refreshes incrementally (`--refresh-index`).
- **Old-library traps the matcher must handle:**
  - Camera filenames repeat across years (thousands of `IMG_0001.JPG`, `DSC_0001.JPG` since 2007). Filename alone never matches; capture time and dimensions are always required.
  - 2007-era photos with no EXIF time or timezone: compare local wall-clock time. Items whose Google time is really the upload date fall to keep (`unmatched`) and get counted per year.
  - Items Immich got from the Google Takeout backfill have an mtime-noon date when EXIF was stripped, so the exact-time match misses them. A separate **near-miss** category (same filename and dimensions, date within 1 day) is reported, never trashed, unless you opt in with `--date-tolerance 1d` after reviewing it.
  - Videos (most of the bytes): also require duration within 1 s. Google transcodes, so compare dimensions and duration, not size.
- **Bytes that actually free quota:** Storage-saver ("High quality") uploads from before June 2021 don't count toward Google quota (`takesUpSpace=false`). The report splits reclaimable bytes into *counts against quota* and *free*. `--only-quota` limits the plan to items that free space.
- **Report sized for review:** `summary.txt` has a per-year table (items, trash, keep by reason, near-miss, quota GB freed). `report.csv` has one row per item. A `sample.csv` holds 25 random trash rows per year for spot checks.
- **Trash in chunks:** at most 25 per call, progress checkpointed in IndexedDB, one year at a time. Before the full run, check Google's current Trash behaviour (size cap and when quota is released) against the docs. Freed space shows only after Trash purges or is emptied by you.

## Repo layout

- `userscript/gphotos-immich-prune.user.js` — single file, no build, Tampermonkey/Violentmonkey. Overlay with three buttons: **Probe**, **Export**, **Trash from plan**.
  - RPCs (ids from GPTK `src/api/api.ts`): library list `lcxiM`, albums `Z5xsfc` (`isShared`), album items `snAcKc`, item info ext `fDcn4b` / batch `EWgK9e`, trash `XwAOJf` (takes dedupKeys). Read the session tokens (`WIZ_global_data` `SNlM0e`/`FdrFJe`) via `unsafeWindow` (Violentmonkey Xray sandbox hides page globals from `window`).
  - Serial calls with 350–750 ms jitter; on 429/5xx back off exponentially, never retry hot.
  - Export record per item: `mediaKey, dedupKey, timestamp, tzOffset, width, height, duration, fileName, size, takesUpSpace, isOwned, isLivePhoto, isOriginalQuality, inSharedAlbum`. Checkpointing and resume via IndexedDB (see Scale).
  - Probe: dumps raw + parsed records for 5 items and one shared album to console; changes nothing. Used to confirm field positions and whether `dedupKey` equals the base64 SHA-1 Immich stores.
- `gphotos_immich_prune/` (Python ≥3.10, **stdlib only**, `pyproject.toml` console script `gphotos-immich-prune`):
  - `immich.py` — pages `POST /api/search/metadata` (`withExif`, `withDeleted:false`) into a cached index: `id, originalFileName, checksum, localDateTime, fileCreatedAt, exif dims, fileSizeInByte, isTrashed, isOffline, livePhotoVideoId`. Key from `IMMICH_API_KEY` env (`asset.read` and `user.read`); URL from `IMMICH_URL`. Never printed. With `--profile`, both come from `profiles.ini` instead (see the README).
  - `match.py` — decisions (below). `cli.py` — `index`, `match`, `report` subcommands; `--refresh-index`.
- `tests/test_match.py` — one focused file of fixture cases for the keep rules and match tiers (deletion tool → data-integrity rigor; nothing broader).
- `README.md` (setup, the three steps, safety model, GPTK credit), `LICENSE` (MIT), `AGENTS.md`, `CLAUDE.md` (`@AGENTS.md`), `.gitignore` (`CLAUDE.local.md`, `*.json` outputs, `report.csv`, `.cache/`).

## Decision rules (`match.py`) — default is KEEP

Keep (never in plan), with reason in the report:
- item in any album whose `isShared` is true, or with a shared link; `isOwned == false` (partner-shared / added by others); unknown album info (fetch failed).

Trash only if an Immich asset matches, is not trashed/offline, and is at least as good:
1. **exact** — `dedupKey` decodes to the same SHA-1 as Immich `checksum` (only if the probe confirms the equivalence; otherwise this tier is disabled).
2. **metadata** — exact filename (case-insensitive, ignoring Google's `(1)` suffix) + same capture instant (compare local wall-clock ±2 s, tolerate tz-less Immich files) + same dimensions (or swapped for rotation).
- Immich resolution or size below Google's original → keep (`degraded`). Google live photo whose Immich match lacks `livePhotoVideoId` → keep (trash removes both halves). Several Google items mapping to one Immich asset → keep all but report them, counting items kept for other reasons or outside the date scope. Unknown size of an original photo, an Immich video for an item without a duration, or several assets within `--date-tolerance` → keep.

`plan.json` carries the inventory hash, creation time and the dedupKey/mediaKey/fileName per item; the userscript refuses a plan older than 7 days or from a different account.

## Trash safety (userscript)

- Shows count + first 20 filenames; requires typing the count to proceed; `--limit`-style "first N only" field for a pilot.
- Before each batch (≤ 25 items) re-fetches item info and drops any item now in a shared album or not owned.
- Never calls empty-trash or permanent delete. Log records every trashed key for restore (`XwAOJf` restore path).

Several people: each has a profile and their own index. Another account's copy counts only when the profile names it in `accept_from`; otherwise it is reported as `other_account` and kept (see `extension_plan.md`).

## Album copy (`albums`)

Userscript "Export albums" writes `google-albums-<name>.json` (non-shared, no shared link), resumable per album. Filenames come from the library records by dedupKey, else batch info. The CLI matches items against the same Immich index, reuses or creates the album, and adds assets; dry run unless `--apply`. Items Immich lacks go to a normal `download-plan.json`, so a from-scratch copy is: download, import, re-run. Shared albums are a later step.

## Verification

1. `python3 -m unittest` in the repo.
2. Probe on the real account → confirm field positions, `isShared`, and dedupKey vs a known Immich checksum (decides tier 1).
3. Export **one small year first** (e.g. an early year). Reload the tab mid-export and confirm it resumes with no duplicates or gaps: the item count should equal Google's count for that year.
4. `match` that year with an `asset.read` + `user.read` key, then read `summary.txt`. Check `sample.csv` against Immich and Google, plus ~10 "keep: shared" and ~10 near-miss rows.
5. Pilot trash with N=10. Confirm the items are in Google Trash, shared albums are unchanged, and one item restores from the log.
6. Then export all years (overnight). Run a full report and review it per year, then trash year by year.
