# GX-03: CLI profiles and `accept_from`

**Status:** DONE (live check pending maintainer) · **Wave:** 0 · **Depends on:** GX-01 · **Size:** M · **Risk:** H

## Goal
`--profile alice` selects the right Google account, Immich account, cache and output folder together, and a person can opt in to accept copies held in named family accounts.

## Files
`gphotos_immich_prune/{profiles.py (new),cli,match,report}.py`, `tests/test_profiles.py` (new), `tests/test_match.py`, `.gitignore`, `README.md`, `AGENTS.md`

## Tasks
1. `profiles.ini`, read with `configparser`, gitignored, found in the working directory or through `--profiles PATH`:

   ```ini
   [alice]
   google = alice@example.com
   immich_url = http://immich.local:2283
   key_env = IMMICH_API_KEY_ALICE
   accept_from = bob
   ```

   Optional `same_immich_as = <profile>` declares that two profiles use one Immich user on purpose; it must name another profile with the same server, and either of the two may carry it. Links form groups (direct or through other profiles).

   `key_env` is the **name** of an environment variable. A value that is not a valid variable name is an error that doesn't echo it, in case someone pastes the key itself.
2. Reject on load: two profiles with the same `google`, an unknown name in `accept_from`, a profile that accepts itself, a missing field.
3. `--profile NAME` on every subcommand: cache `.cache/<name>/prune.db` next to the profiles file, default output `out/<name>/` in the working directory. Refuse an inventory or album export whose account isn't the profile's (case-insensitive). The cache records the account of the first accepted export and refuses another one (use a new profile name). Without `--profile`, `match`, `missing` and `albums` refuse an export whose account `./profiles.ini` lists, naming the profile, and refuse a `profiles.ini` that can't be parsed. README: a cache used without profiles can be copied to `.cache/<name>/` to keep its album links.
4. A profile's index is bound at its first refresh. If the key later resolves to another Immich user, **refuse**; don't rebuild. Two profiles that resolve to one Immich user without being in one `same_immich_as` group are refused before binding, as are profiles of one group that resolve to different users; `profiles check` reports both. While the profile is unbound, `match`, `missing`, `albums` and `index` compare with every key that is set; an unreachable server is noted, and an unreadable cache of a profile whose user is then unknown is an error.
5. `profiles check`: per profile, whether the key is set, the Immich user name, missing and unneeded permissions (`GET /api/api-keys/me`), index age. Exit 1 if any profile is unusable.
6. `match.decide(db, records, opts, others=())`, where each `other` has a label, a db and `accepted`. Per item, exactly:
   1. `own = decide_one(db, rec, opts)`. If it is trash, done.
   2. If `own.reason` is not one of `unmatched`, `near_miss`, `degraded`, `duration_mismatch`, `live_photo_no_video`, done. Policy keeps never reach another account.
   3. Try accepted accounts in the listed order with the same `decide_one`. The first trash wins and records `owner`.
   4. Then the non-accepted profiles. If one would be trash, keep with the new reason `other_account` and name the owner in the note.
   5. Otherwise return `own`.
7. `many_to_one` groups by the owner's Immich user **and** Immich id, never by profile name. The user id alone identifies the user: one server can be reached by two addresses. `only_quota` runs last, as today.
8. Other accounts are read through their own profile, key and index, with the same age limit. An **accepted** account whose index can't be refreshed is an error. A non-accepted one is skipped with a notice.
9. `Decision`, `report.csv` and plan items gain `owner`; plan items also gain `immichId`.
10. `missing` treats an accepted account's copy as present only if the checksum matches or `decide_one` would trash on it, and says how many each owner covered; a non-accepted one is missing. The loose name-and-day test is for the person's own library only. `albums` uses the person's own assets only.
11. Refuse HTTP redirects in `immich._request`: `urllib` resends `x-api-key` to the new address, even on another host (confirmed in the GX-01 review). Tell the user to set the URL to the final address.

## Guards
- inventory account ≠ profile account
- key resolves to a different user than the bound one
- two profiles on one Immich user without `same_immich_as`
- a `same_immich_as` link between two different users
- export or profile names another Google account than the cache's
- an accepted account's merely similar photo never hides an item from `missing`
- policy keeps never reach step 3
- non-accepted copy never becomes trash
- accepted account with a stale, unreachable index → error
- a redirect is refused before the key is sent on
- first use compares with every set key, and an unreadable cache can't hide a wrong one
- an export of a listed account without `--profile` is refused

## Acceptance
- [x] Copy only in Bob's account: `other_account` without the opt-in, trash with `owner=bob` with it.
- [x] A shared or not-owned item stays kept even when an accepted account has a perfect copy.
- [x] Without `--profile`, results equal GX-01's, unless `./profiles.ini` lists the export's account.
- [x] No key value appears in any output, error or file.

## Do not
Use partner sharing as a source for another account's assets.

## Verify
The gate. Then `profiles check` with two real profiles, and one `match` per profile.
