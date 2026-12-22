# gphotos-immich-prune — agent notes

Trash Google Photos items that Immich provably already has. Browser userscript (export + trash) plus a stdlib-only Python matcher (dry run). Spec: `docs/design.md`. Family/extension plan: `docs/extension_plan.md`; tickets and status: `docs/tickets/README.md`; review process: `docs/workflow.md`.

## Commands

The gate (run both before every commit):

```
python3 -m unittest discover -s tests
node --check userscript/gphotos-immich-prune.user.js
```

CLI: `python3 -m gphotos_immich_prune {index,match,missing,report}` (needs `IMMICH_URL`, `IMMICH_API_KEY` for index/match).

## Layout

- `userscript/gphotos-immich-prune.user.js` — single file, no build. Probe / Export / Trash from plan / Download from plan.
- `gphotos_immich_prune/` — `store.py` (sqlite), `immich.py` (paging), `match.py` (decision rules), `report.py`, `cli.py`.
- `tests/test_match.py` — the only test file; keep rules and match tiers.
- `docs/design.md` — approved design. `THIRD_PARTY_NOTICES` — GPTK MIT notice.

## Invariants

- Default is KEEP. Trash needs a positive match; any unknown (album info, owner, filename, dims, duration) keeps.
- Never permanent delete, never empty Trash. The only write RPC is `XwAOJf` with action 1 (move to Trash).
- Read-only everywhere except the userscript's "Start trash". "Download from plan" only requests zips (`yCLA7` token, `dnv2s` poll; ported from GPTK, unverified live) and never calls `XwAOJf`.
- A download plan lists exactly what Immich lacks, so it must never load as a trash plan: items live under `downloads` (never `items`) with `"kind": "download"`; trash plans carry `"kind": "trash"` and `loadPlan` refuses any other kind.
- Python stays stdlib-only, Python >= 3.10. The Immich key is never printed or logged.
- PUBLIC repo: no LAN IPs, private hostnames, filesystem paths, usernames or real filenames in tracked files or commits. Example Immich URL: `http://immich.local:2283`. Run the grep in Review focus before committing.

## Settled decisions

- Google side runs in the browser (official Library API lost library-wide read in 2025 and has no delete).
- State lives in IndexedDB (records, list cursor, info cursor, shared index, trash log), not localStorage.
- Serial RPCs with 350-750 ms jitter; exponential backoff on 429/5xx; auth failure = re-read tokens, then pause for a tab reload.
- Exact-checksum tier is off unless `--exact-checksum` (dedupKey == SHA-1, confirmed; see Traps).
- Near-miss dates are reported only; `--date-tolerance` is the opt-in.
- Batch info `EWgK9e` first; per-item `fDcn4b` fallback when it returns no fileName.

## Traps

- Field positions were ported from GPTK; a live Probe (Dec 2026) confirmed them: timestamp and tzOffset in ms, video duration in ms, ownership via `it[7]`, `sourceCode` filled for owned items, batch info `EWgK9e` carries fileName.
- Shared-album item mediaKeys differ from library mediaKeys; only the dedupKey matches. Never drop the dedupKey from the shared index or the re-check.
- dedupKey is the base64 SHA-1 Immich stores (confirmed on mobile-uploaded assets), so `--exact-checksum` is safe to use.
- Album-item keys may differ from library mediaKeys, so the shared index stores both mediaKey and dedupKey.
- Camera filenames repeat across years; filename alone never matches.
- Immich `localDateTime` is wall-clock stored as UTC; compare against Google `timestamp + tzOffset`.
- `fDcn4b` has no explicit "not in any album" signal; the re-check relies on the export-time shared index plus live album flags.
- Browsers may block multiple automatic downloads; allow them for photos.google.com.

## Review focus

- Every path in `match.decide_one` that can return `trash`; each must have a test.
- Trash path in the userscript: re-check, 25-item cap, typed-count confirm, plan age/account checks.
- Leaks: `grep -rnE '192[.]168|anathema[s]it|[/]mnt[/]nas|[/]home[/]' --exclude-dir=.git .` must be empty.
