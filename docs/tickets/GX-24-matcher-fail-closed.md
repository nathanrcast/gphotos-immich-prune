# GX-24: Matcher — fail closed on unknown and ambiguous matches

**Status:** DONE · **Wave:** 0 · **Depends on:** GX-01, GX-03 · **Size:** S · **Risk:** H

## Goal
`match` never marks an item `trash` when another Google item may be the source of the same Immich asset, or when a value needed to prove the copy is unknown.

## Context
Found in review, reproduced offline:
- **A kept sibling didn't count.** `many_to_one` counted only `trash` rows. With only `Trip (1).JPG` in Immich and that Google item in a shared album, `Trip (2).JPG` a second apart matched its asset and was trashed.
- **A video without a Google duration** matched an Immich video on name, time and dimensions alone.
- **A missing size**, on either side, skipped the smaller-file check for original-quality photos.
- **`--date-tolerance`** picked the nearest of several assets that fit.
- **`match` accepted an old inventory** silently, although album and sharing flags come from the export.
- **`--year` with `--to`** ignored `--to`; `--from`/`--to` used UTC while `--year` used local time.

## Files
`gphotos_immich_prune/{match,cli,report}.py`, `tests/test_match.py`, `tests/test_index_owner.py`, `README.md`, `AGENTS.md`, `docs/design.md`, `docs/tickets/GX-06-matcher-port.md`

## Tasks
1. `many_to_one`: every record claims the assets it matches by name and time (or checksum), whatever its own decision, in the person's index and in each accepted one. A smaller copy is claimed too, and so is every asset that fits an ambiguous tolerance. A `trash` row becomes `many_to_one` if any asset its record claims has another claimant. Other rows keep their reason. Records with the same `dedupKey` are not exempt. A `near_miss` outside the tolerance claims nothing.
2. An Immich `VIDEO` matched to a Google record with no duration that isn't a live photo is `duration_mismatch`.
3. A photo whose `isOriginalQuality` is not `False` is `degraded` when either size is missing. This doesn't change which of several assets is chosen.
4. With `--date-tolerance`, more than one fitting asset is `near_miss`.
5. `match` warns when an inventory has no `exportedAt` or one older than 7 days, and writes the oldest into `plan.json` as `exportedAt` (`null` if any lacks it). A warning, not a refusal.
6. `--year` with `--to` is rejected (`--year` with `--from` already was). `--from`/`--to` use local time.

The exact-checksum tier is unchanged by tasks 2 and 3: the bytes are the same.

## Guards
- a policy-kept record claims its asset
- a record kept for another reason claims its asset, including a smaller copy and every fit of an ambiguous tolerance
- claims are collected in accepted accounts too
- a contested claim in any index keeps, also when the copy is borrowed from another account
- video asset without a Google duration
- unknown size of an original photo
- two assets within the tolerance
- export-date warning and `exportedAt` in the plan
- `--year` with `--to`
- local-time date range

## Acceptance
- [x] Each guard, removed on its own, fails a test.
- [x] Tasks 1-4 only turn `trash` into keeps (old and new matcher compared on 40,000 random libraries).

Task 6 moves which items a `--from`/`--to` range selects, by up to the time zone offset.

## Do not
Change the userscript.

## Verify
The gate.
