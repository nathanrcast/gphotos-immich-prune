# GX-06: Matcher port, shared vectors, differential fuzz

**Status:** TODO · **Wave:** 2 · **Depends on:** GX-03, GX-05 · **Size:** L · **Risk:** H

## Goal
`match.js` makes the same decision as `match.py`, for the same reason, on every input.

## Files
`extension/lib/{match,norm}.js`, `tests/vectors/*.json`, `tests/test_vectors.py`, `tests/js/match.test.js`, `tests/js/run_cases.js`, `tests/parity.py`, `.github/workflows/ci.yml`, `AGENTS.md`

## Interface (other tickets build on this)
```js
// norm.js
nameKey(name)            decodeChecksum(value) → hex | null
parseIsoMs(s)            parseNaiveMs(s)            parseDurationS(v)
toRow(asset) → { id, name, nameKey, checksum, localMs, utcMs, width, height, size, durationS, type, trashed, offline, liveVideoId, ownerId }
// match.js
buildIndex(rows) → { byName(nameKey), byChecksum(hex) }      // trashed and offline rows excluded
decide(records, index, opts, others = [], user = '') → Decision[]
                                    // user: Immich user id of `index`; others: [{ label, index, accepted, user }]
inImmich(record, index) → 'checksum' | 'name_time' | ''     // own library only
holdsCopy(record, index) → bool                              // another account: checksum, or decide_one would trash (default opts)
```
Pure functions: no DOM, no browser APIs, no clock.

Rules for several accounts, as `match.py` has them:
- `owner` is `''` for the person's own copy, otherwise the label of the account holding it.
- A trash from an accepted account is that account's decision (`tier`, `immichId`, `note`) with `owner` set.
- An `other_account` row is a keep that carries the other account's `owner`, `tier` and `immichId`; its note is `<label>'s account holds a good copy; it counts only if accept_from names <label>`.
- `many_to_one` groups by (Immich user id of the owner, `immichId`). Two labels with one user are one owner. The server is left out on purpose: one server can have two addresses. An `other` without a user id counts under its label.
- `many_to_one` counts claimants, not `trash` rows: every loaded record (`unscoped` ones too) claims in the own and each accepted index (`_claims`), whatever its decision, and a `trash` row with any contested claim keeps ([GX-24 task 1](GX-24-matcher-fail-closed.md)). `only_quota` runs after it and touches only `trash` rows.
- Both change only `decision`, `reason` and `note`; `owner`, `tier` and `immichId` stay.
- The step order per item and the five reasons that reach another account: [GX-03 task 6](GX-03-cli-profiles.md).

## Tasks
1. Turn every case in `tests/test_match.py`, and the `others` cases from GX-03, into JSON vectors: records, assets, options, others, expected decisions. Python and JS tests both read them.
2. Port `decide_one`, `_match`, `_claims`, `_doubtful`, `_timeline`, `_size_unknown`, `_evaluate`, `_degraded`, `_dt`, the sort keys, `decide` with `others`, `many_to_one`, `only_quota`, and `in_immich`.
3. `parity.py --seed N --count M` makes random libraries biased towards trouble, runs both sides (Node as a subprocess) and prints the first difference as a new vector. Include: repeated names, `(1)` suffixes, missing extensions, names with accents and non-Latin letters, swapped and slightly different sizes, missing or null fields, equal-distance ties, times at 2,000/2,001 ms and at one day, live photos, videos, several accounts.
4. CI runs `parity.py` with a fixed seed and 20,000 items.

## Traps
- Python `lower()` and JS `toLowerCase()` differ on a few characters, such as `İ`. Where they do, both sides must agree or keep the item; decide with a vector.
- Python sorts by tuple with the id last. Compare ids by code point, not `localeCompare`.
- `datetime.fromisoformat` and `Date.parse` accept different strings. Parse explicitly.
- Durations: integers are milliseconds, strings are `H:MM:SS.fff`.
- JS `undefined` and `null` both mean unknown, and unknown keeps.

## Guards
Every branch in `decide_one` that returns keep, and the `accepted` check. Each needs a vector that turns to trash when the branch is removed.

## Acceptance
- [ ] Every `test_match.py` case exists as a vector, and passes in both languages.
- [ ] 100,000 random items over 10 seeds: zero differences in decision, reason, tier, owner and Immich id.
- [ ] AGENTS: invariant 4 of `extension_plan.md`.

## Do not
Improve a rule while porting it. If Python looks wrong, report it; a rule change is its own PR on both sides.

## Verify
`node --test "tests/js/**/*.test.js" && for s in $(seq 10); do python3 tests/parity.py --seed $s --count 10000; done`
