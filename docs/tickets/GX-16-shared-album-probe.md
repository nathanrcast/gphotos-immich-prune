# GX-16: Probe shared albums from two accounts

**Status:** TODO · **Wave:** 4 · **Depends on:** GX-14 · **Size:** S · **Risk:** – · **[HUMAN]**

## Goal
Know, not guess, what Google returns about a shared album before GX-17 relies on it.

## Files
`extension/ui/shared-probe.js`, `extension/lib/google-parse.js`, `tests/js/google-parse.test.js`, this ticket (findings)

## Questions
1. Do GPTK's positions in the `snAcKc` response hold? Album owner at `d[3][5]`, members at `d[3][9]`; each person's id at `[0]`, Google id at `[1]`, name at `[11][0]`.
2. Do two members see the **same** `mediaKey` for the same album? If not, what is stable: owner id plus creation time?
3. Do two members see the same `dedupKey` for the same item?
4. Can a member's own person id be learned from their account, so mapping needs no typing?
5. Is a person who left the album, or an album opened only by link, distinguishable from a member?
6. What does a deactivated account look like in the member list?

## Tasks
1. A read-only probe that runs for both people on one album the maintainer picks, and prints **answers only**: yes, no or a position. No names, ids or titles.
2. Add the confirmed fields to `google-parse.js` with `ShapeError` checks.

## Acceptance
- [ ] All six questions answered here for a family-owned album, and 1 to 3 for an album owned by an outsider.
- [ ] GX-17 updated if an answer changes its design.

## Do not
Write anything to Google or Immich, or record a name, id or title.

## Verify
The gate, then the probe run for both people.
