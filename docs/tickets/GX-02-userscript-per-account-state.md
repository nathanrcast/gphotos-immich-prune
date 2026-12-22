# GX-02: Userscript — separate saved state per Google account

**Status:** DONE (live check pending maintainer) · **Wave:** 0 · **Depends on:** PR #6 merged · **Size:** M · **Risk:** H

## Goal
Two Google accounts in one browser (`/u/0`, `/u/1`) each keep their own progress and trash log, and a run stops if the account changes under it.

## Context
IndexedDB is per origin, so every account on photos.google.com shares the database `gphotos-immich-prune`. `ensureAccount` protects it by refusing the second account until "Reset saved progress", which deletes the first account's trash log.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js` (new), `tests/js/fakes/` (new: minimal IndexedDB and DOM), `.gitignore`, `README.md`, `AGENTS.md`

## Tasks
1. Pick the database per account. If the existing `gphotos-immich-prune` database has `meta.account` equal to the current account, keep using it. Otherwise use `gphotos-immich-prune:<first 16 hex of SHA-256(account)>`. **Never move or copy records.**
2. If the old database has records but no `meta.account`, treat it as nobody's: leave it untouched, log it, use the new name.
3. Pin the account when a job starts. In `rpc()`, compare `readTokens().account` with the pinned one before every send, and after every token re-read. On a difference, throw and leave the progress as it is.
4. "Reset saved progress" clears the current account's database only. If its trash log has entries, download the log first.
5. Show the active account in the overlay header.
6. Put the sanitised local part of the address in downloaded names (`google-inventory-alice-2015.json`, `trash-log-alice.json`), so two accounts' files can't be confused. Widen `.gitignore` to match, and check every README example still works.
7. Tests load the script text in `node:vm` with the fakes and append an export **in the test**. Never ship a test hook: the page could call it.
8. Bump the version.

## Guards
- old database used only for its recorded account
- account compared before every send
- reset limited to one account
- plan account must equal the active account (exists today; add a test)

## Acceptance
- [x] Account B exports and resets with account A's records, cursors and trash log unchanged.
- [x] Progress saved by v0.4 for account A resumes after the update.
- [x] If the account changes between two calls, the second is not sent.
- [ ] **[HUMAN]** `/u/0` and `/u/1` each export a small year; Stop and resume work for both.

## Do not
Change RPC payloads, pacing or the trash rules.

## Verify
The gate, then the HUMAN box.
