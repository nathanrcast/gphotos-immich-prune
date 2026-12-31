# gphotos-immich-prune

Free up Google Photos storage after moving your library to [Immich](https://immich.app) — without a blind "delete everything".

`gphotos-immich-prune` moves a Google Photos item to **Google Trash** only when your Immich server provably holds an equal-or-better copy of it. Items in **shared albums** and items **you don't own** (partner sharing, photos others added to albums) are never touched. Every step before the last one is read-only, so you get a full dry-run report before anything changes.

It also works the other way: it can list everything Google has that Immich doesn't, and have Google build zips of those items so you can backfill Immich before you prune. And it can copy your non-shared Google albums to Immich.

> **Status: alpha (userscript v0.10).** The matcher is tested, and the export, match and trash flow has run against a real library of about 40,000 items. The browser side talks to undocumented Google Photos endpoints, and the zip download is newer and less proven. Album copying is new and has not yet run on a real account. Run **Probe** first, pilot with 10 items (or 1 zip), and keep your Immich backups healthy. Reports from Probe runs are welcome as issues (strip your filenames first).

## Contents

- [How it works](#how-it-works)
- [Why it runs in the browser](#why-it-runs-in-the-browser)
- [Requirements](#requirements)
- [Install](#install)
- [Walkthrough](#walkthrough)
- [Download what only Google has](#download-what-only-google-has)
- [Copy albums to Immich](#copy-albums-to-immich)
- [Several people: profiles](#several-people-profiles)
- [Large libraries: year by year](#large-libraries-year-by-year)
- [Matching rules](#matching-rules)
- [Output files](#output-files)
- [CLI reference](#cli-reference)
- [Safety model](#safety-model)
- [Undoing a trash run](#undoing-a-trash-run)
- [Privacy](#privacy)
- [Troubleshooting](#troubleshooting)
- [Limitations](#limitations)
- [Contributing](#contributing)
- [Credit](#credit) · [License](#license)

## How it works

```
 photos.google.com (your logged-in tab)          your computer                       Immich
 ┌──────────────────────────────┐   inventory   ┌───────────────────────────┐  asset.read  ┌────────┐
 │ userscript: 0 Probe          │──── JSON ────▶│ CLI: 2 match  (dry run)   │◀─────────────│  API   │
 │             1 Export         │               │   summary.txt report.csv  │  user.read   └────────┘
 │             3 Trash from plan│◀── plan.json ─│   sample.csv  plan.json   │
 │                              │               │                           │
 │   Download from plan         │◀─ download- ──│ CLI: missing              │
 │   (Google builds zips)       │   plan.json   │   missing.csv             │
 └──────────────────────────────┘               └───────────────────────────┘
```

1. **Export** (read-only) — the userscript lists your Google library, works out which items are in shared albums or shared links, and downloads an inventory JSON.
2. **Match** (read-only, the dry run) — the CLI pages your Immich assets into a local SQLite cache, decides *trash* or *keep* for every Google item, and writes a human-readable report plus a `plan.json` of items to trash.
3. **Trash** — the userscript loads `plan.json`, re-checks every item live, and moves the survivors to Google Trash (recoverable for 60 days).

Only step 3 changes anything, and only by moving items to Trash. The optional backfill path (`missing`, then **Download from plan**) only asks Google to build zips; it changes nothing in your library. The optional [album copy](#copy-albums-to-immich) writes only to Immich, and only with `--apply`.

## Why it runs in the browser

Since **31 March 2025** the official Google Photos Library API only returns media that the calling app itself uploaded, and it has never had a delete method. There is no supported way for a third-party tool to read your whole library or trash items.

So the Google side uses the same internal `batchexecute` calls that the Google Photos web app makes, from a userscript running in your own logged-in tab. No password, cookie or token ever leaves the browser. The matching logic lives in a small, dependency-free Python CLI so it can be read, tested and run offline against your Immich server.

**Disclaimer:** these are undocumented endpoints. They can change or break without notice, and automated use may be against Google's terms of service. You use this at your own risk.

## Requirements

- A desktop browser with **Tampermonkey** or **Violentmonkey**.
- **Python 3.10+** (standard library only — no packages to install).
- An **Immich** server you can reach from the machine running the CLI, and an API key with only the **`asset.read`** and **`user.read`** permissions ([copying albums](#copy-albums-to-immich) needs three more). Tested with Immich v4 (cursor paging); older servers fall back to page numbers.
- Your photos already in Immich (via the mobile app, an external library, Takeout import, `immich-go`, etc.). Anything Immich doesn't have is simply kept.

## Install

**Userscript**

1. Install [Tampermonkey](https://www.tampermonkey.net/) or [Violentmonkey](https://violentmonkey.github.io/).
2. Open [`userscript/gphotos-immich-prune.user.js` (raw)](https://raw.githubusercontent.com/nathanrcast/gphotos-immich-prune/main/userscript/gphotos-immich-prune.user.js) — the extension offers to install it. Or create a new script and paste the file in.
3. Open <https://photos.google.com>. A small overlay appears at the bottom right.
4. Allow **multiple downloads** for photos.google.com when the browser asks (exports are one file per year, and downloads are one zip at a time).

Tampermonkey and Violentmonkey update the script from this repo. An update only takes effect in a tab after you reload it, so a run already in progress keeps the version it started with.

**CLI**

```bash
git clone https://github.com/nathanrcast/gphotos-immich-prune
cd gphotos-immich-prune
python3 -m gphotos_immich_prune --help        # run from the checkout
# or: pip install .   →   gphotos-immich-prune --help
```

**Upgrading:** `plan.json` files made by earlier versions may rest on a partner's copy, because partner assets shared into your timeline counted as yours. Update the CLI (`git pull`) as well as the userscript, which updates itself, reload every open Google Photos tab, then re-run `match`. The userscript refuses a trash plan without an Immich owner, as older CLIs wrote them. It shows which Immich account a plan was checked against: read that before typing the count.

**Immich API key** — Immich → Account Settings → API Keys → New key, grant only `asset.read` and `user.read` (plus the ones listed under [Copy albums to Immich](#copy-albums-to-immich) if you use it). Then:

```bash
export IMMICH_URL=http://immich.local:2283
export IMMICH_API_KEY=...            # read from the environment, never printed or logged
```

Delete the key in Immich when you're finished.

## Walkthrough

### 0. Probe (once, read-only)

Press **Probe**. It fetches a handful of items and one shared album, prints the raw and parsed responses to the browser console, and downloads `probe-alice.json` (the name carries the part of your Google address before the `@`, here `alice@example.com`). Use it to confirm that:

- items parse with sensible dates, sizes and dimensions;
- shared albums are detected, and `sharedKeyCheck` finds sampled shared-album items in the library under the keys Export relies on (also compare its `sharedAlbumCount` with the shared albums listed at photos.google.com/sharing);
- batch info returns filenames (otherwise Export falls back to a slower per-item lookup);
- whether Google's `dedupKey` equals the SHA-1 Immich stores (Probe prints it as hex — compare with a known asset). Only if it does should you use `--exact-checksum`. On the library this was built against it matched for every item uploaded from a phone;
- `downloadZip` shows `tokenOk: true` and `downloadUrlPresent: true` before you use **Download from plan**. It asks Google to build a zip of two small items and downloads nothing.

Shared-album items carry different internal keys from the same items in your library; Export and the live re-check match them by `dedupKey`. If `sharedKeyCheck` logs a WARNING, don't trash anything.

`probe-alice.json` contains your filenames; review it before sharing.

### 1. Export (read-only)

Fill the scope — a **year** (e.g. `2015`) or a **from/to** date range — and press **Export**. Leaving the scope blank exports everything.

Export lists the library, builds the shared-album/shared-link index, collects filename, size, quality and "counts against storage" for each item, and downloads `google-inventory-alice-<year>.json`. Progress is saved in IndexedDB: if you **Stop**, reload, or the laptop sleeps, press Export again with the same scope and it resumes. A listing is reused, or an unfinished one resumed, for 7 days from when it started; after that the next Export lists the scope again from the top, adds what is new and keeps the details already read. Listing never removes an item from the saved progress, not even one since trashed, so the export can hold more items than Google shows. A shared-album index is reused, or a half-built one resumed, for one hour; after that it is built again. If it can't be read completely, every item is exported with unknown membership, which `match` keeps; the log warns about it, and the next Export builds the index again. **Reset saved progress** clears it for the account the tab is signed in to. If that account's trash log has entries, it is downloaded first and you are asked to confirm you have the file; Cancel keeps everything.

### 2. Match (the dry run)

```bash
python3 -m gphotos_immich_prune match google-inventory-alice-2015.json --year 2015 --out out/2015
```

If your goal is freeing Google storage, add `--only-quota`: uploads from before June 2021 usually don't count toward your quota, so trashing them frees nothing (see [Large libraries](#large-libraries-year-by-year)). Add `--exact-checksum` once Probe has shown that `dedupKey` matches Immich's SHA-1.

The first run pages your Immich assets into `.cache/prune.db`. It re-pages automatically when the cache is older than `--max-index-age` hours (default 6) or was built for a different Immich user or server than the current `IMMICH_URL` and `IMMICH_API_KEY`; `--refresh-index` forces it. With both variables unset, a cache that is still fresh is used offline, without any check against a key, and the CLI prints whose it is; with only one set, the run stops. A cache made by an earlier version is rebuilt once. Then read:

- `out/2015/summary.txt` — per-year counts: trash, each keep reason, and GB freed;
- `out/2015/sample.csv` — 25 random *trash* rows per year: open a few in Immich and Google and check they really are the same photo;
- `out/2015/report.csv` — every item with its decision and reason.

Nothing in Google or Immich changes. Repeat with different flags as often as you like.

Example `summary.txt`:

```
year  items  trash  degraded  near_miss  shared_album  unmatched  quota_GB  free_GB
----  -----  -----  --------  ---------  ------------  ---------  --------  -------
2015   1842   1512        12        103            61        154      7.84     0.00
total  1842   1512        12        103            61        154      7.84     0.00
```

### 3. Trash from plan

1. In the overlay, pick `out/2015/plan.json` under **Trash plan**. It shows the count and the first 20 filenames.
2. For the first run, enter **10** in *first N only (pilot)*.
3. Type the item count into the confirm box and press **Start trash**. The box is cleared as the run starts, so each run is confirmed on its own.
4. Check those items in Google Photos → Trash and confirm your shared albums are intact.
5. Clear the pilot field and run the rest of the plan.

Each batch (at most 25) is re-checked live first; anything now in a shared album, not owned, renamed or with a changed key is skipped. Items another tab has trashed since the plan was loaded are left out, and the log says how many. A skipped or failed item is tried again by a plan made after that happened (once the reason is gone, export and match again; don't just run `match` on the old inventory, whose album and sharing data is out of date). An item skipped as renamed or with a changed key stays skipped until **Reset saved progress**. Loading a plan says how many items are retried and why they were left out. A `trash-log-alice.json` with every trashed key is downloaded (also via **Download log**). A run that stops early downloads nothing, but what it did is saved: use **Download log**. Plans older than 7 days, or made for a different Google account, are refused — re-export and re-match instead. The age is checked again at Start and before each batch, and a plan without a creation time, or dated more than a day ahead, is refused.

### Several Google accounts in one browser

Each Google account has its own saved progress and trash log, so `/u/0` and `/u/1` can be worked on without resetting anything. The overlay header shows which account the tab is on. A running job stops, without sending anything more, if that account changes. Progress saved by v0.4 stays with the account that made it.

Downloaded file names carry the part before the `@`, so keep each account's files apart when passing them to the CLI (`google-inventory-alice-*.json`). Two addresses with the same part before the `@` get the same file names.

## Download what only Google has

To backfill items Immich lacks, build a download plan and let Google build zips:

```bash
python3 -m gphotos_immich_prune missing google-inventory-alice-*.json --out out/missing
```

This writes `download-plan.json` (items under a `downloads` key, `"kind": "download"`; the trash loader refuses it) and `missing.csv`, and prints a per-year table. It is deliberately inclusive: an item counts as already in Immich only if its checksum or a same-name asset within a day matches, and by default only items you own are listed. Downloading extra is harmless; your importer should skip what Immich already has.

In the overlay, run **Probe** first and check `downloadZip` in `probe-alice.json` (token ok, file name, URL present). Then pick the plan under **Download plan**, set the zip size (GB), enter a small *first N zips only (pilot)*, and press **Start download**. Zips are built by Google, polled until ready, and land in the browser's download folder one at a time (30 s apart); allow multiple downloads for photos.google.com. Progress resumes after Stop or reload. It is kept per item, so you can change the zip size between runs, and *first N zips* counts the zips still to do. `download-log-alice.json` records each zip. Progress saved by v0.7 or earlier is not carried over: those zips are requested again. Import the zips with your own importer. Download only creates a zip; nothing in Google changes.

## Copy albums to Immich

Recreates your **non-shared** Google albums in Immich, whether or not the photos are there yet. Albums that are shared or have a shared link are left out.

**Do this before trashing.** Trashing a photo also takes it out of its Google albums, so an export made afterwards no longer lists it. Photos you restore from Google Trash should return to their albums.

1. In the overlay, press **Export albums** (read-only; the scope fields don't apply). It downloads `google-albums-alice.json`, and resumes after Stop or a reload.
2. Give the Immich key `asset.read`, `user.read`, `album.read`, `album.create` and `albumAsset.create`. A dry run needs only the first three.
3. Dry run, then read the table, `albums.csv` and `album-items.csv`:

   ```bash
   python3 -m gphotos_immich_prune albums google-albums-alice.json --out out/albums
   ```

4. Try one album, then do the rest:

   ```bash
   python3 -m gphotos_immich_prune albums google-albums-alice.json --out out/albums --only "Summer 2025" --apply
   python3 -m gphotos_immich_prune albums google-albums-alice.json --out out/albums --apply
   ```

**Photos not in Immich yet:** the same command writes `download-plan.json` with every album item Immich lacks. Fetch those with **Download from plan**, import them, then run the `--apply` command again with `--refresh-index`. An album is created once at least one of its photos is in Immich, and later runs add the rest.

How it behaves:

- **Only adds.** It creates albums and adds photos. It never removes, renames or shares anything in Immich, and changes nothing in Google. Re-running is safe.
- **Existing albums:** an Immich album with the same title is filled rather than duplicated, unless it is shared, even if only since an earlier copy (that would expose private photos), or several albums have that title. Those are skipped, with the reason in the table.
- **Matching** is by checksum, then filename and time within 2 seconds, then filename, dimensions and a date within a day if exactly one Immich photo fits. Anything less certain is listed as `ambiguous` and not added.
- **Not copied:** album descriptions, covers, text and custom order. Untitled albums are skipped.
- If the export log says items have no filename, add `--inventory google-inventory-alice-*.json`.

## Several people: profiles

A profile ties one Google account to one Immich account, so the right key, cache and output folder are picked together. Without `--profile` the commands work as before, with one exception: when `profiles.ini` in the current folder lists the Google account of an inventory or album export, `match`, `missing` and `albums` refuse and name the profile to use, so a forgotten `--profile` can't match Bob's photos against Alice's library. A `profiles.ini` there that can't be parsed stops them too.

Create `profiles.ini` in the folder you run the CLI from, or point at it with `--profiles PATH`. It holds Google addresses, and only a file named `profiles.ini` is git-ignored:

```ini
[alice]
google = alice@example.com
immich_url = http://immich.local:2283
key_env = IMMICH_API_KEY_ALICE

[bob]
google = bob@example.com
immich_url = http://immich.local:2283
key_env = IMMICH_API_KEY_BOB
```

| Field | Meaning |
|---|---|
| `google` | The Google account of the inventory and album export. Anything else is refused. No two profiles may share one. The cache remembers it from the first export it accepts. |
| `immich_url` | That person's Immich server. Use the final address: redirects are not followed. |
| `key_env` | The **name** of the environment variable holding their Immich key, never the key itself. Profiles sharing a variable must share a server. |
| `accept_from` | Optional, comma-separated profile names whose copies also count. Empty by default. |
| `same_immich_as` | Optional, one other profile name. Says that both use the same Immich user on purpose (see below). Needs the same `immich_url`. |

A profile name may use letters, digits, `-` and `_` (up to 32).

### Keeping your album links

If you already used the tool without profiles, `.cache/prune.db` holds which Immich album each Google album was copied to. **Before your first `--profile` run**, copy it into the profile of the person whose cache it was, and nobody else's:

```bash
mkdir -p .cache/alice
cp .cache/prune.db .cache/alice/prune.db    # next to profiles.ini; only if that cache was Alice's
```

A copy that recorded its Immich user stays bound to that user: with another user's key the run stops. A cache from an earlier version has no recorded user yet, so set everyone's keys or run `profiles check` first.

### Walkthrough: Alice and Bob

Each person creates their own key with the permissions above. Then run `profiles check` **before the first `index` or `match`**: it shows which Immich user each key belongs to while nothing is bound yet.

```bash
export IMMICH_API_KEY_ALICE=...
export IMMICH_API_KEY_BOB=...

python3 -m gphotos_immich_prune profiles check
python3 -m gphotos_immich_prune match google-inventory-alice-2015.json --profile alice   # writes out/alice/
python3 -m gphotos_immich_prune match google-inventory-bob-2015.json --profile bob       # writes out/bob/
```

`profiles check` says for each profile whether the key is set, which Immich user it is, which permissions are missing or unneeded and how old the index is. It exits with status 1 if any profile is unusable, including when two profiles turn out to be the same Immich user.

Alice's items are matched against Alice's Immich account. A photo that only Bob's account holds is **kept** and reported as `other_account`. For that, `match` also reads the other profiles' accounts, each with its own key and index; one that can't be read is skipped with a note.

If Alice decides that Bob's copy is enough (say he uploaded the whole holiday for both of them), she adds `accept_from = bob` to her section. Those items then go into her plan with `owner` = `bob`, and `match` warns how many there are per person.

> **This can leave Alice without her own copy.** After trashing, those photos exist for her only as long as Bob keeps them, and only if she can see them in Immich.

With `accept_from`, Bob's account must be readable: if his index is out of date and can't be refreshed, the run stops. `missing` also leaves out what Bob holds, and prints how many (`not listed because bob holds a copy: N`). For Bob's account that takes the same bytes, or a copy good enough to trash on; a photo that merely has the same name and roughly the same time stays in Alice's download plan. `albums` only ever adds her own assets.

### One person, two Google accounts

Two profiles may point at the same Immich user only if one of them says so, because otherwise it usually means a key ended up in the wrong variable, and Alice's photos would be checked against Bob's library:

```ini
[alice]
google = alice@example.com
immich_url = http://immich.local:2283
key_env = IMMICH_API_KEY_ALICE

[alice-work]
google = alice.work@example.com
immich_url = http://immich.local:2283
key_env = IMMICH_API_KEY_ALICE
same_immich_as = alice
```

Without that line, `match`, `missing`, `albums` and `index` stop as soon as they can see it (below), before binding or writing anything. Links add up: with three or more Google accounts, a chain works, and so does every profile naming the same one. The line has to be true: if linked profiles turn out to be different Immich users, the same commands stop and `profiles check` reports it.

### When a shared Immich user is noticed

A command can only compare with the keys it reads and with the users that other profiles' caches are bound to.

| Situation | Profiles whose key is read, if set |
|---|---|
| Your profile isn't bound yet (for `missing`, also an account it accepts) | all of them, for `match`, `missing`, `albums` and `index` |
| Afterwards, `match` | all of them |
| Afterwards, `missing` | yours and the accepted ones |
| Afterwards, `albums` and `index` | yours only |

- A profile with neither a key set nor a cache can't be compared. Set everyone's keys for the first run, or run `profiles check`.
- If another profile's server can't be asked during that first run, a note names it and the run carries on.
- A damaged or busy cache of a profile that yours neither accepts nor links to is noted as not compared. It stops the run while your profile isn't bound and that profile's key can't say who it is, because the cache is then the only way to catch a wrong key.

### How profiles behave

- The cache is `.cache/<name>/prune.db` in the folder of the profiles file, wherever you run from. Output goes to `out/<name>/` in the current folder (`--out` changes it). `--db` can't be combined with `--profile`.
- The first refresh pins the cache to that Immich user and says so: `profile alice is now bound to Immich user …`. Read that line, above all when only one person's key is set, because nothing can then tell a wrong key apart. If the key later belongs to another user, the run stops; fix the key or use a new profile name. A new server address for the same user just re-pages.
- The first accepted export pins the cache to that Google account. Changing or swapping `google =` under the same name stops the run; use a new profile name. `report` prints the account its decisions belong to.
- Run `profiles check` before the first `index`. If the very first run used the wrong key, delete the `.cache/<name>/` it created, then fix the key.
- `IMMICH_URL` and `IMMICH_API_KEY` are not used with `--profile`; if set, a note says they were ignored.
- If a profile's key variable is unset, only that profile's own fresh cache is reused, marked `offline: not checked against a key`. This also applies to an accepted account.

## Large libraries, year by year

Libraries going back 15+ years with tens of thousands of items work best one year at a time:

```
for each year:  Export year → match --year → read summary + sample → pilot 10 → trash the rest
```

- **Time:** listing is fast. Per-item details are fetched serially with a 350–750 ms random gap; if batch info lacks filenames the fallback is about one item per half-second (≈ 8 h for 60k items). Leave the tab open overnight — it resumes if interrupted.
- **Memory:** state lives in IndexedDB and SQLite, not in RAM or localStorage, so library size isn't a limit.
- **Old cameras:** `IMG_0001.JPG` / `DSC_0001.JPG` repeat many times over the years. A filename alone never matches — the capture time and dimensions must agree too.
- **Photos without EXIF:** if Google's date is really the upload date, they show up as `unmatched` and are kept.
- **Photos you imported into Immich from Google Takeout/downloads:** Google strips EXIF from some files, so Immich may date them by file time and the exact-time match misses. They appear as `near_miss`. Review a sample; if they look right, re-run with `--date-tolerance 1d`.
- **Storage that actually frees up:** "High quality"/Storage-saver uploads from before June 2021 don't count toward your quota. In practice, years before 2021 often free almost nothing. Run `match` over all years once, read the `quota_GB` column, and only trash the years where it is worth it. `summary.txt` splits `quota_GB` (frees space) from `free_GB` (doesn't); `--only-quota` limits the plan to items that free space.

## Matching rules

The default for every item is **keep**. Only assets owned by the user of your API key count (plus accounts you name in [`accept_from`](#several-people-profiles)): Immich also returns the assets of partners shown in your timeline, and those are skipped. An item is marked *trash* only if **all** hold:

1. It is owned by you and is in no shared album or shared link (and that information was fetched successfully).
2. An Immich asset that is not trashed or offline has:
   - the same filename (case-insensitive; Google's `(1)` duplicate suffix ignored),
   - the same capture time within 2 seconds (compared as local wall-clock, or UTC),
   - the same dimensions (90° rotation allowed),
   - for videos, the same duration within 1 second. An Immich video for a Google item without a duration doesn't count.
3. The Immich copy is not lower resolution, and for original-quality photos (or unknown quality) not a smaller file, with both sizes known.
4. For a Google live/motion photo, the Immich copy also has its video part.
5. No other Google item matches the same Immich asset, including items that are kept (in a shared album, not yours, a worse copy) or outside `--year`/`--from`/`--to`. An item that matches nothing still counts against every asset its name and capture time allow, whatever its dimensions; without a filename it counts by time, without a time by filename, without both not at all. With `--date-tolerance` the window widens to the tolerance, so records without a filename keep a lot; `match` prints how many there are. Only the loaded inventory files are seen: a sibling in a file you didn't pass (the next year's export, say) can't be counted.

Optional tiers:

- `--exact-checksum` — Google `dedupKey` equals Immich's SHA-1 checksum. Off by default; enable only after Probe shows the two agree.
- `--date-tolerance 1d` — accept a same-name, same-dimension match whose date differs by up to the given gap, if only one asset fits.

Keep reasons in the report:

| Reason | Meaning |
|---|---|
| `shared_album` | In a shared album or shared link — trashing would remove it there. |
| `not_owned` / `unknown_owner` | Partner-shared or added by someone else, or ownership couldn't be read. |
| `unknown_album_info` | Album membership couldn't be fetched — kept to be safe. |
| `no_timestamp` | Google returned no capture time. |
| `unmatched` | Immich has no asset with this name, time and size. |
| `near_miss` | Same name and dimensions, date off by up to a day, or several assets within the tolerance (then only an exact checksum lets an accepted account's copy count, as for an Immich video against an item without a duration). See `--date-tolerance`. |
| `degraded` | Immich's copy is lower resolution or smaller than Google's original, or a size is unknown. |
| `duration_mismatch` | Video length differs, or Google gave none for an Immich video. |
| `live_photo_no_video` | Immich has the still but not the motion part. |
| `many_to_one` | Several Google items match one Immich asset — ambiguous. |
| `other_account` | Only another [profile](#several-people-profiles)'s account holds a good copy, and yours doesn't accept it. The note names the account. |
| `only_quota_free` / `only_quota_unknown` | Excluded by `--only-quota`. |

## Output files

| File | Written by | Contents |
|---|---|---|
| `probe-<name>.json` | userscript | Raw + parsed samples for diagnosis. |
| `google-inventory-<name>-<year>.json` | userscript | One record per item: keys, timestamp, tz offset, dimensions, duration, filename, size, quality, ownership, shared flag. |
| `.cache/prune.db` | CLI | SQLite cache of Immich assets and the last match. |
| `summary.txt` | CLI | Per-year table of decisions and GB freed. |
| `report.csv` | CLI | `year, decision, reason, tier, file_name, media_key, dedup_key, size, takes_up_space, immich_id, owner, note` for every item. `owner` is empty for your own account, otherwise the profile whose copy the row refers to. |
| `sample.csv` | CLI | Same columns, 25 random trash rows per year. |
| `plan.json` | CLI | Items to trash (`"kind": "trash"`), account id, Immich user id and name, scope, inventory hash, creation time; each item has `owner` and `immichId`. |
| `trash-log-<name>.json` | userscript | Every item moved to Trash, with timestamps and skip reasons. |
| `download-plan.json` | CLI `missing` | Items Immich lacks, under `downloads` (`"kind": "download"`), and the Immich user id and name. |
| `missing.csv` | CLI `missing` | Missing items and bytes per month. |
| `google-albums-<name>.json` | userscript | Non-shared albums and their items. |
| `albums.csv` / `album-items.csv` | CLI `albums` | Planned action per album / match status per item. |
| `download-log-<name>.json` | userscript | Each zip: chunk, items, Google's file name, size, status. |

`<name>` is the part of the Google address before the `@`. All of these contain your filenames and are git-ignored.

## CLI reference

```
python3 -m gphotos_immich_prune [--db PATH] COMMAND ...

index                          page your own Immich assets into the cache
match INVENTORY.json [...]     dry run: write summary.txt, report.csv, sample.csv, plan.json
    --year YYYY | --from YYYY-MM-DD --to YYYY-MM-DD   local capture date
    --date-tolerance 1d        opt in: accept near-miss dates within the gap (s/m/h/d)
    --exact-checksum           opt in: match dedupKey against Immich SHA-1
    --only-quota               plan only items that free Google storage
    --refresh-index            re-page Immich before matching
    --max-index-age HOURS      re-page automatically when older than this (default 6)
    --out DIR                  output directory (default: .)
missing INVENTORY.json [...]   list Google items Immich lacks: write download-plan.json, missing.csv
    --year YYYY | --from YYYY-MM-DD --to YYYY-MM-DD   local capture date
    --include-not-owned        also list items you don't own
    --refresh-index / --max-index-age HOURS   as for match
    --out DIR                  output directory (default: .)
albums GOOGLE-ALBUMS.json      copy non-shared albums to Immich (dry run unless --apply)
    --apply                    create the albums and add the photos
    --only TITLE / --exclude TITLE   pick or skip an album (repeatable)
    --inventory FILE [...]     fill filenames the album export lacks
    --refresh-index / --max-index-age HOURS   as for match
    --out DIR                  output directory (default: .)
report [--year YYYY] [--out DIR]   re-render outputs from the last match
profiles check                 check each profile's key, user, permissions and index
```

`match` warns when an inventory is older than 7 days or has no export date: album and sharing flags date from the export. Export again before trashing.

Every command also takes `--profile NAME` and `--profiles PATH` (see [profiles](#several-people-profiles)).

Without `--profile`, `match`, `missing` and `albums` refuse an export of an account listed in `./profiles.ini`, and `--db` defaults to `.cache/prune.db`. `index` and `albums` need `IMMICH_URL` and `IMMICH_API_KEY`. So do `match` and `missing` whenever they have to re-page Immich, which is when the cache is empty, older than `--max-index-age`, made by an earlier version, or `--refresh-index` is given. Set both or neither: with only one, the run stops. When both are set, `match`, `missing` and `albums` check that the cache belongs to that server and key user, and re-page if not. Surrounding whitespace is ignored; `IMMICH_URL` must not contain a user name or password, and must be the final address: redirects are refused, because following one would send the API key on. If another run changes the same `--db` while one is matching, one of them stops with an error.

## Safety model

- **Default keep.** Every unknown — missing album info, owner, filename, dimensions or duration — keeps the item.
- **Your own Immich copy only**, unless a profile names others in `accept_from`. A partner's asset, or one with no owner, never counts. A cache built for another Immich user or server is not reused, and a key whose user can't be read stops the run. The exception is offline use: with `IMMICH_URL` and `IMMICH_API_KEY` both unset, `match` and `missing` reuse a fresh cache without checking it against a key. Read the owner it prints (also at the top of `summary.txt`) before trashing.
- **One write call to Google.** The only modifying request is "move to Trash". On the Immich side, only `albums --apply` writes, and it only adds. The tool never empties Trash and never deletes permanently.
- **Typed confirmation and a pilot field** before any trash run.
- **Live re-check** of each batch against the current state of your library.
- **The log comes first.** Items are saved as `unknown` before a trash call is sent. A trash call is never repeated without a fresh re-check unless the answer was a clear "not done". If the log can't be saved, the run stops and downloads the entries it could not save.
- **Plan expiry and account check** — stale or foreign plans are refused.
- **Trash and download plans can't be swapped.** A download plan lists exactly what Immich *doesn't* have, so it keeps its items under `downloads`, not `items`, with `"kind": "download"`. The trash loader refuses it.
- **Fresh Immich data.** `match` re-reads Immich when its cache is older than 6 hours (`--max-index-age`), so a plan is never built on old Immich data. Use `--refresh-index` if you deleted from Immich in the last few hours.
- **Polite pacing.** Serial requests with random 350–750 ms gaps; exponential backoff on HTTP 429/5xx; on auth errors it refreshes tokens, then pauses and asks for a reload rather than skipping items.

## Undoing a trash run

Everything trashed sits in **Google Photos → Trash** for 60 days; select and **Restore**. `trash-log-<name>.json` lists what was moved and when, so you can find it. Storage is only released once Trash is emptied or the items expire.

Each entry has a `status`:

| `status` | Meaning |
|---|---|
| `trashed` | Google confirmed the move. It is never overwritten by another status. |
| `skipped` | Failed the live re-check, so it was not sent. A later plan tries it again. |
| `failed` | Google rejected the call for this item with an error code taken to mean nothing was done. A later plan tries it again. |
| `unknown` | A trash call was sent and no clear answer came back (lost reply, timeout, server error, any other error code, closed tab). **The item may be in Trash.** |

For `unknown` items, look in **Google Photos → Trash** and restore anything you want back. They do not count as done: load the plan again and each one is listed, put after all other items (new ones first, then retried ones), re-checked and, only if it still passes as a normal library item, sent again. One that does not pass stays `unknown`, even if it is in Trash: the tool does not yet read the Trash to confirm it.

## Privacy

Everything runs locally. The userscript talks only to photos.google.com in your own session; the CLI talks only to your Immich server. Nothing is sent anywhere else, and there is no telemetry.

## Troubleshooting

- **No overlay on photos.google.com** — check the userscript is enabled for the site and reload.
- **Items are `unknown`** — see [Undoing a trash run](#undoing-a-trash-run): look in Google Photos → Trash, then load the plan again if you want them retried.
- **`could not save the trash log`** — usually the disk or the browser's storage is full. Keep the downloaded `trash-log-unsaved-<name>.json` (if there is one) together with a **Download log**, free some space, reload and load the plan again.
- **Export stops with an auth message** — your session token expired; reload the tab and press Export again (it resumes).
- **Only the first year file downloaded** — allow multiple downloads for photos.google.com.
- **`Immich rejected the API key (HTTP 403); it needs …`** — the Immich key needs `asset.read` and `user.read`; `albums` also needs `album.read`, `album.create` and `albumAsset.create`.
- **`same_immich_as says … are one Immich user, but …`** — the two belong to different users. Remove the line, or fix the wrong key, then run `profiles check`.
- **`profiles … are the same Immich user`** — usually a key in the wrong variable. Fix it, then run `profiles check`. If it really is one person with two Google accounts, add [`same_immich_as`](#one-person-two-google-accounts).
- **`profiles.ini lists the Google account of …`** — add `--profile NAME`, as the message says.
- **`this key belongs to another Immich user than the profile's index`** — fix the key. Only if the key is right was the cache bound by a wrong one: delete the file the message names. That also drops that profile's album links and stored decisions.
- **`the cache of profile … can't be read`** — another run may be using it; wait and retry. A damaged file has to be deleted, which drops that profile's album links and stored decisions.
- **`Immich answered with a redirect`** — set the URL to the address the server ends up at (often the `https://` one).
- **Everything is `unmatched`** — compare a known photo in the Probe file and Immich: filename, dimensions and time should agree. A wrong timezone shows as a whole-hour offset; please open an issue with the (redacted) Probe output.
- **Lots of `near_miss`** — usually Immich copies that came from Google downloads with EXIF stripped; see `--date-tolerance`.
- **`the Google account in this tab changed`** — the job stopped before sending anything under the other account. Reload the tab on the account you want and press the button again; progress is saved per account.
- **A zip is "not ready after 15 min"** — Google is still building it or refused it. It is left not-done; press **Start download** again later to retry it.
- **Zip downloads don't start** — allow multiple downloads for photos.google.com, and check the browser isn't blocking downloads from hidden frames.
- **Firefox + Violentmonkey: Probe shows no session tokens** — the script reads page data through `unsafeWindow`; make sure its `@grant unsafeWindow` header is intact.

## Limitations

- Undocumented Google endpoints: field positions and units come from Google Photos Toolkit and may drift. Probe exists to catch that.
- Archived and locked-folder items aren't treated specially beyond the rules above; the Locked Folder isn't visible to the web app at all.
- Items only in someone else's shared album aren't in your library and can't be trashed by you anyway.
- **Phone copies go too.** Google syncs deletions to devices with Google Photos backup turned on, so trashing a backed-up phone photo usually removes it from the phone as well. That's fine if Immich is your copy; if you want to keep the phone copies, turn off backup on every phone first and pilot one item.
- No restore command; use Google Photos → Trash.
- Zips contain what Google stores. For Storage-saver uploads that is Google's compressed copy, not your original.
- A zip is marked done once its download starts. If the browser download then fails, retry that zip by making a new plan with `missing`.

## Contributing

Issues and PRs are welcome. Run the checks before sending a change:

```bash
python3 -m unittest discover -s tests
node --check userscript/gphotos-immich-prune.user.js
node --test "tests/js/**/*.test.js"
```

## Credit

RPC ids, payload shapes and response layouts come from [Google Photos Toolkit](https://github.com/xob0t/Google-Photos-Toolkit) by xob0t (MIT). See `THIRD_PARTY_NOTICES`.

## License

MIT — see `LICENSE`.
