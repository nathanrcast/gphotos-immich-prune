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
1. `many_to_one`: every loaded record claims, whatever its own decision and also when `--year`/`--from`/`--to` leaves it out, in the person's index and in each accepted one. It claims the asset it matched by checksum, or the chosen name-and-time match and every nearest one of the same dimensions; a tolerance match also claims same-name assets within 2 s of other dimensions. If it matched none, an ambiguous tolerance included, it claims by name and time, ignoring dimensions, within 2 s or the date tolerance; a record without a filename claims by time, one without a time claims every asset of its name, one without both claims nothing. A `trash` row becomes `many_to_one` if any asset its record claims has another claimant. Other rows keep their reason. Records with the same `dedupKey` are not exempt. Not every dimension-matching asset inside the window is claimed, which would keep whole same-name bursts.
2. An Immich `VIDEO`, or an asset without a type, matched to a Google record with no duration that isn't a live photo is `duration_mismatch`.
3. A photo whose `isOriginalQuality` is not `False` is `degraded` when either size is missing. This doesn't change which of several assets is chosen.
4. With `--date-tolerance`, more than one fitting asset is `near_miss`.
5. `match` warns when an inventory has no `exportedAt` or one older than 7 days, and writes the oldest into `plan.json` as `exportedAt` (`null` if any lacks it). A warning, not a refusal.
6. `--year` with `--to` is rejected (`--year` with `--from` already was). `--from`/`--to` use local time.
7. After the person's own index found an ambiguous tolerance, or a video for a record without a duration, another account's copy counts only on an exact checksum match.
8. With `--date-tolerance`, `match` prints how many records have no filename.

The exact-checksum tier is unchanged by tasks 2 and 3: the bytes are the same.

## Guards
- a policy-kept record claims its asset
- a record kept for another reason claims its asset, including every smaller copy and every fit of an ambiguous tolerance
- a missing filename, time or dimension, or differing dimensions, doesn't lose the claim
- a record outside the date scope claims
- a policy-kept record claims in the exact-checksum tier
- accounts that aren't accepted claim nothing
- the nearest assets are claimed when the sort prefers another
- a tolerance match claims the close asset of other dimensions
- a doubtful own match borrows only on an exact checksum
- the count of records without a filename
- the last millisecond of the nameless window
- claims are collected in accepted accounts too
- a contested claim in any index keeps, also when the copy is borrowed from another account
- video or untyped asset without a Google duration
- the size rule leaves videos alone
- unknown size of an original photo
- two assets within the tolerance
- export-date warning and `exportedAt` in the plan
- `--year` with `--to`
- local-time date range and its edges

## Acceptance
- [x] Each guard, removed on its own, fails a test.
- [x] Tasks 1-4 only turn `trash` into keeps (old and new matcher compared on 40,000 random libraries).

Task 6 moves which items a `--from`/`--to` range selects, by up to the time zone offset.

Only the loaded inventory files are seen; a sibling in another file can't claim.

## Do not
Change the userscript.

## Verify
The gate.
