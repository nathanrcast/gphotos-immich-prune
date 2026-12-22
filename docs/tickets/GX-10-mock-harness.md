# GX-10: Two-account mock harness

**Status:** TODO · **Wave:** 2 · **Depends on:** GX-07, GX-08, GX-09 · **Size:** M · **Risk:** –

## Goal
One command runs the real extension in a real Chromium against fake servers, and checks the isolation matrix without touching anyone's photos.

## Files
`tests/e2e/{run,browser,fake-google,fake-immich,fixtures}.js`, `tests/e2e/matrix/*.js`, `AGENTS.md` (§ Commands)

## Tasks
1. `fake-google.js`: HTTPS on localhost. Serves `/`, `/u/0/` and `/u/1/` with a `WIZ_global_data` for two accounts, and `batchexecute` for the nine operations with in-memory libraries. It rejects a token used on the wrong account's path, records every call, and has switches: change the account behind `/u/1`, expire the session, answer 429, drop a response, change a response shape.
2. `fake-immich.js`: two servers. Server one has Alice and Bob with partner sharing on, so each one's search returns both people's assets. Implements `users/me`, `api-keys/me`, `search/metadata` (cursor), `assets/{id}`, album and upload calls. Enforces permissions and owners, and records every call.
3. `browser.js`: starts `$CHROME_BIN` headless with a temporary profile, `--load-extension`, `--host-resolver-rules="MAP photos.google.com 127.0.0.1:<port>"` and `--ignore-certificate-errors`. Drives it over CDP with Node's built-in `WebSocket`. The certificate comes from `openssl` at start-up.
4. Permission prompts can't be clicked headless, so the harness loads a **copy** of the extension with the fake Immich hosts moved into `host_permissions`.
5. Matrix rows 1 to 4, 6 and 8 at module level now. Rows 5, 7, 9 and 10 are named, skipped tests that say which ticket completes them.
6. Any call to a host other than the fakes fails the run.

## Acceptance
- [ ] `node tests/e2e/run.js` passes from a clean clone, given Node 22, `openssl` and `CHROME_BIN`; no npm install.
- [ ] Removing the account check in the relay makes row 1 or 2 fail.
- [ ] Fixtures are invented; nothing is copied from a real Probe.
- [ ] Skipped rows are printed as skipped, not counted as passed.

## Notes
Branded Chrome no longer accepts `--load-extension`; use Chromium or Chrome for Testing. Try it in CI with a Chromium already on the runner, otherwise keep it a local step and say so in `AGENTS.md`. Firefox is covered by the live checks.

## Verify
`CHROME_BIN=/path/to/chrome node tests/e2e/run.js`

## Do not
Copy real responses into fixtures, or add a test-only switch to the shipped extension.
