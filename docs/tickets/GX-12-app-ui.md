# GX-12: App UI — family dashboard, setup, review

**Status:** TODO · **Wave:** 3 · **Depends on:** GX-06, GX-07, GX-09 (runs beside GX-11 against its interface) · **Size:** L · **Risk:** –

## Goal
Someone who has never seen a terminal can set up two people, scan both, and see what would be trashed and why.

## Files
`extension/{app.html,app.js,app.css}`, `extension/ui/*.js`, `extension/lib/report.js`, `tests/js/report.test.js`, `README.md`

## Tasks
1. **Family dashboard:** one row per person with Setup → Inventory → Albums → Backfill → Trash, the state of each, and one clear next action.
2. **The active person is always visible:** name, Google address and Immich user in a fixed header with a per-person colour, repeated on every confirm.
3. **Setup:** pick a connected Google tab (or open one with a link), enter the Immich URL and key, then show "Alice (alice@example.com) → Immich user *Alice*" and ask for confirmation. List missing and unneeded permissions. Explain what "remember key" means.
4. **Accepting other accounts:** a checkbox per other person, off by default, with one sentence on the consequence: "Alice may end up without her own copy".
5. **Review:** totals by year and reason, quota freed, `other_account` split by owner, filters, 25 random trash rows per year, CSV in the CLI's columns.
6. Thumbnails side by side are best effort: Immich needs `asset.view`, Google's may not load. Always link to the item on both sides.
7. Log panel, progress and Stop.
8. Create empty view modules for albums, shared albums, backfill, import and finish, registered in `app.js`, so later tickets each fill their own file and don't collide.

## Rules
- Text goes in with `textContent`. Filenames and album titles are untrusted.
- Keyboard usable, light and dark, no external fonts or requests.
- Plain words in the UI: "keep" and "move to Google Trash", not reason codes alone.

## Acceptance
- [ ] In the harness: set up Alice and Bob, scan, review and export CSV using only the UI.
- [ ] A filename containing `<img onerror>` renders as text.
- [ ] Switching person mid-job never changes which person the job runs for.
- [ ] README: install and first-run section for the extension.

## Do not
Add a trash button (GX-13).

## Verify
The gate, the E2E run, and screenshots of every view in the PR, made with harness data.
