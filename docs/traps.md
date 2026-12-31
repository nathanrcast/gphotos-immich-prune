# Traps and settled decisions

Read this before changing the userscript's Google calls, the matcher or the album copy. Rules that must always hold are in `AGENTS.md` § Invariants.

## Traps

- Trashed items drop out of Google album listings: export albums before trashing.
- `Export albums` is untested on a live account; the item layout was checked only against a Probe of a shared album.
- `album_map` in the sqlite cache links Google albums to Immich ones; without it, re-runs fall back to the title.
- Field positions were ported from GPTK; a live Probe (Dec 2026) confirmed them: timestamp and tzOffset in ms, video duration in ms, ownership via `it[7]`, `sourceCode` filled for owned items, batch info `EWgK9e` carries fileName.
- Shared-album item mediaKeys differ from library mediaKeys; only the dedupKey matches. Never drop the dedupKey from the shared index or the re-check.
- dedupKey is the base64 SHA-1 Immich stores (confirmed on mobile-uploaded assets), so `--exact-checksum` is safe to use.
- Album-item keys may differ from library mediaKeys, so the shared index stores both mediaKey and dedupKey.
- Immich `search/metadata` also returns assets of partners shown in the timeline; filter on `ownerId`.
- Camera filenames repeat across years; filename alone never matches.
- Immich `localDateTime` is wall-clock stored as UTC; compare against Google `timestamp + tzOffset`.
- A listing that Google cuts short looks complete. Items it never showed claim nothing, so a new same-name sibling can match alone; items listed before keep their claim.
- What `fDcn4b` returns for an item already in Trash has never been observed. Nothing may infer `trashed` from it.
- The error codes in a rejected reply are assumed to be gRPC status codes (unverified). Any code not listed under Invariants is treated as unclear.
- `fDcn4b` has no explicit "not in any album" signal; the re-check relies on the export-time shared index plus live album flags.
- Browsers may block multiple automatic downloads; allow them for photos.google.com.
- Firefox runs the userscript in a content-script sandbox: copy page-owned typed arrays (e.g. the `crypto.subtle.digest` result) with `Array.from` before calling their methods.

## Settled decisions

- Google side runs in the browser (official Library API lost library-wide read in 2025 and has no delete).
- State lives in IndexedDB (records, list cursor, info cursor, shared index, trash log), not localStorage.
- Serial RPCs with 350-750 ms jitter; exponential backoff on 429/5xx; auth failure = re-read tokens, then pause for a tab reload.
- Exact-checksum tier is off unless `--exact-checksum` (dedupKey == SHA-1, confirmed; see Traps).
- Near-miss dates are reported only; `--date-tolerance` is the opt-in.
- Batch info `EWgK9e` first; per-item `fDcn4b` fallback when it returns no fileName: for that batch only, and for the whole account after 3 such batches in a row.
