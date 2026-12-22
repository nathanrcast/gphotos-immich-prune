# GX-14: Real-data parity and live pilot — Stage A done

**Status:** TODO · **Wave:** 3 · **Depends on:** GX-13 · **Size:** S · **Risk:** H · **[HUMAN]**

## Goal
Evidence, on two real accounts, that the extension decides exactly as the CLI does and trashes only what it said it would.

## Files
`tests/compare_reports.py` (new), this ticket (results)

## Tasks
1. `compare_reports.py a.csv b.csv`: compares decision, reason, tier, owner and Immich id by media key. Prints counts by difference and exits 1 on any. It prints filenames only with `--show`.
2. **[HUMAN]** For each of two people: scan in the extension, export the inventory, run the CLI with `--profile` on it, and compare the two reports. Refresh both indexes just before.
3. **[HUMAN]** In Chromium and in Firefox: pilot 10 items for person one. Check that they are in Google Trash, the shared albums are intact, one item restores, and person two's library and saved state are unchanged. Then swap.
4. Record counts and yes/no answers here. No names, filenames or keys.

## Acceptance
- [ ] Zero differences for both people.
- [ ] Pilot passes for both people, in both browsers.
- [ ] README status line updated. Wave 6 (publishing) may now be planned.

## If it fails
Any difference blocks trashing. Add it as a vector (invented names, same shape), fix it under GX-06's rules, and start this ticket again.

## Guards
- `compare_reports.py` exits 1 on any difference, on a missing item and on an empty file

## Verify
`python3 tests/compare_reports.py out/alice/report.csv alice-extension.csv`
