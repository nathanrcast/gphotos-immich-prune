# gphotos-immich-prune

Free up Google Photos storage after moving your library to [Immich](https://immich.app), without trusting a blind "delete everything". It moves a Google Photos item to **Google Trash** only when your Immich server provably has an equal-or-better copy, and it never touches items in shared albums or items you do not own.

Everything defaults to **keep**. A read-only dry run shows exactly what would be trashed before anything changes.

## Why it runs in the browser

Since 31 March 2025 the official Google Photos Library API can only see items an app created itself, and it never had a delete call. There is no supported way to read a whole library or trash items programmatically. This tool therefore uses the same internal `batchexecute` calls the Google Photos web app makes, from a userscript running in your own logged-in tab. The matching logic lives in a stdlib-only Python CLI so it can be tested and reviewed.

**Disclaimer:** these are undocumented internal endpoints. They can change or break at any time, and using them may be against Google's terms. Use at your own risk, start with a pilot of a few items, and keep your Immich backups healthy. Items go to Trash (recoverable for 60 days); the tool never empties Trash or deletes permanently.

## Install

1. Userscript: install Tampermonkey or Violentmonkey, then add `userscript/gphotos-immich-prune.user.js` as a new script. Open `https://photos.google.com` and an overlay appears at the bottom right.
2. CLI (Python 3.10+, no dependencies): `pip install .` gives `gphotos-immich-prune`, or run `python3 -m gphotos_immich_prune` from a checkout.
3. Immich: create an API key with only the `asset.read` permission, then

```
export IMMICH_URL=http://immich.local:2283
export IMMICH_API_KEY=...
```

The key is read from the environment and never printed or logged.

## Probe once, then three steps

Only the last step writes anything.

0. **Probe** (overlay button, read-only). Prints raw and parsed responses for a few items to the console and downloads `probe.json`. Use it once to confirm the field positions work for your account and whether batch info carries filenames. It contains your filenames, so review it before sharing.
1. **Export** (read-only). Pick a year (or a date range), press Export. It lists the library, finds shared albums and shared links, collects filename, size and quality, and downloads one `google-inventory-<year>.json` per year. Progress is checkpointed in IndexedDB; reload or crash and press Export again to resume.
2. **Match** (CLI, the dry run):

```
gphotos-immich-prune match google-inventory-2015.json --year 2015 --out out/2015
```

This indexes Immich into `.cache/prune.db` (first run pages every asset; use `--refresh-index` to re-page later) and writes `summary.txt` (per-year table), `report.csv` (one row per item with the decision and reason), `sample.csv` (25 random trash rows per year for spot checks) and `plan.json`. Nothing in Google or Immich is changed.

3. **Trash from plan** (overlay). Load `plan.json`. The overlay shows the count and the first 20 filenames, wants you to type the count, and has a "first N only" field for a pilot. Each batch (at most 25) is re-checked live; items now in a shared album, no longer owned, renamed or with a changed key are skipped. Items move to Trash and `trash-log.json` is downloaded. Plans older than 7 days or from another account are refused.

## What gets matched

Trash requires an Immich asset that is not trashed or offline and is at least as good:

- same filename (case-insensitive, ignoring Google's `(1)` suffix), same capture time (within 2 s, wall-clock or UTC) and same dimensions (rotation tolerated). Filename alone never matches, because camera names repeat across years.
- videos also need duration within 1 s.
- opt-in `--exact-checksum` matches the Google `dedupKey` against Immich's SHA-1 checksum; leave it off unless the probe shows they are the same value.

Everything else is kept, with a reason in the report: `shared_album`, `not_owned`, `unknown_album_info`, `degraded` (Immich copy smaller), `live_photo_no_video`, `duration_mismatch`, `many_to_one`, `near_miss` (same name and size, date off by up to a day; trashed only if you pass `--date-tolerance 1d` after reviewing them), `unmatched`.

`--only-quota` limits the plan to items that count against your Google quota (Storage-saver uploads from before June 2021 do not, so trashing them frees nothing).

## Large libraries, year by year

For tens of thousands of items, work one year at a time: export year, match `--year`, read `summary.txt` and `sample.csv`, pilot 10, then trash the rest of that year. Per-item info can take hours if batch info does not carry filenames; it is serial with jitter by design, so leave the tab open overnight. Allow multiple downloads for photos.google.com or the browser may block the per-year files.

## Safety model

- Default KEEP; every unknown keeps.
- Serial calls with 350-750 ms jitter, exponential backoff on 429/5xx. On an auth error it re-reads tokens, then pauses and asks for a tab reload, never skipping items.
- The only write call moves items to Trash. No empty-trash, no permanent delete.
- Freed space shows up only after Trash is purged or emptied by you in Google Photos.

## Credit

The RPC ids, payload shapes and response layouts come from [Google Photos Toolkit](https://github.com/xob0t/Google-Photos-Toolkit) by xob0t (MIT). See `THIRD_PARTY_NOTICES`.

## License

MIT. See `LICENSE`.
