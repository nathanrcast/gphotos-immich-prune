# Family migration and browser extension — plan

Goal: move a whole family from Google Photos to Immich, one person at a time or several side by side, without anyone losing a photo. Work items and status: [`tickets/README.md`](tickets/README.md). How work is built and reviewed: [`workflow.md`](workflow.md). Today's tool: [`design.md`](design.md).

Examples use Alice and Bob, `alice@example.com` and `http://immich.local:2283`.

## Why the current tool is not enough

| Gap | Effect | Fixed by |
|---|---|---|
| Immich's `search/metadata` also returns assets of partners who are shown in your timeline, and the index ignores `ownerId` | A partner's copy counts as proof that *your* Google photo is safe to trash | GX-01 |
| The Immich index cache is not tied to the API key that built it, and is reused for 6 h | Switching keys matches Bob's Google items against Alice's index | GX-01 |
| The userscript has one IndexedDB for photos.google.com, shared by `/u/0` and `/u/1` | A second Google account can only start after "Reset saved progress", which deletes the first account's trash log | GX-02 |
| No way to say which Google account belongs to which Immich account | The user has to get it right by hand on every command | GX-03, GX-09 |
| Immich sends no CORS headers in production | A page or content script can't call it; only an extension page with host permission can | GX-05 |

## Settled decisions

- **Whose copy counts:** only the person's own Immich account. A copy found in another configured account is kept and reported as `other_account`. Accepting named accounts is a per-person opt-in (`accept_from`), empty by default.
- **Scope:** the extension does the full move, in stages that are each useful alone: A check and trash, B albums, C backfill.
- **Shared albums:** recreated in Immich and shared with the mapped family accounts. Items in them are never trashed by this tool.
- **One matcher rule set.** `match.py` stays the reference. `match.js` must agree with it on shared vectors and on random libraries.
- **Shared albums and zip import live in the extension only.** The CLI and userscript get multi-account safety, not new migration features.
- **Plain JavaScript, Manifest V3, no bundler, no runtime dependencies, one manifest for Chromium and Firefox.**

## Profiles

A profile ties **one Google account to one Immich account**.

| Field | Source |
|---|---|
| `id`, `label` | generated; the user names it |
| `googleAccount` | read from the Google Photos page (`WIZ_global_data.oPEP7c`), never typed in the extension |
| `immichUrl` | the user |
| `immichUserId`, `immichUserName` | `GET /api/users/me` with that profile's key |
| `acceptFrom` | other profile ids whose copy also counts; empty by default |
| options | exact checksum, only-quota, date tolerance |

- A Google account belongs to exactly one profile. Several profiles may use the same Immich account (one person with two Google accounts), but only on purpose: the app asks explicitly before creating a second profile on the same Immich user, and the CLI needs `same_immich_as` in `profiles.ini`. Such links form groups, and a declared link between two different users is refused. Otherwise one person's key in another's profile would silently count the wrong library. Different Immich servers are fine.
- `/u/N` is **not** an identity: the number shifts when an account signs out. It is only a route to a tab.
- `acceptFrom` accounts are read with **their own** key and index. Partner sharing is never used as a source.
- Changing an existing binding means a new profile. A replaced key must resolve to the same Immich user.

## Extension architecture

```
 app.html (full tab, extension origin)                    photos.google.com tab (one per account)
 ┌─────────────────────────────────────────┐   named op   ┌───────────────────────────────┐
 │ UI · job runner · matcher · IndexedDB   │─────────────▶│ content/relay.js (ISOLATED)   │
 │ lib/google.js   pacing, backoff, parse  │ expectAccount│   fixed op list, sends the RPC│
 │ lib/pacer.js    timers in a Web Worker  │◀─────────────│ content/page-tokens.js (MAIN) │
 │ lib/immich.js ──────────▶ Immich server │  raw payload │   reads the session tokens    │
 └─────────────────────────────────────────┘              └───────────────────────────────┘
```

- `popup.html` only opens `app.html`, so there is no background script and no Chrome/Firefox difference there.
- The relay is stateless. It reads tokens fresh for every call, compares the tab's account with `expectAccount`, and refuses before sending on a mismatch. It accepts named operations, never raw RPC ids. The trash operation takes at most 25 keys and hard-codes action 1.
- The app does the pacing (350–750 ms, serial, exponential backoff). Timers run in a dedicated worker because browsers slow timers in hidden tabs.
- One job at a time across all profiles, held with `navigator.locks`, so a second app tab can't start another.

### Storage

| Database (extension origin) | Holds |
|---|---|
| `gip-main` | profiles, remembered keys, job state |
| `gip-g-<profileId>` | that Google account's records, shared index, decisions, trash log, album and download progress |
| `gip-i-<hash(server + userId)>` | one Immich account's index; shared by profiles that use the same account |

Separate databases rather than a profile column: a forgotten filter then can't mix two people's data.

**Keys** live in `storage.session` (memory only). "Remember on this computer" is opt-in, stores them unencrypted in `gip-main`, and says so. Never `storage.local`: content scripts can read it.

### Permissions

- `host_permissions`: `https://photos.google.com/*`. Firefox lets the user withhold it, so check and ask.
- `optional_host_permissions`: `http://*/*`, `https://*/*`. The app requests only the user's Immich host, at runtime, inside the click handler. Match patterns carry **no port**: Firefox rejects ports, and a pattern without one covers every port.
- `permissions`: `storage` only.
- `content_security_policy.extension_pages` is set explicitly so that Firefox's default `upgrade-insecure-requests` doesn't break a plain `http://` server on the home network.

### Immich API key

| Used for | Permissions |
|---|---|
| Check and trash | `asset.read`, `user.read` (`asset.view` optional, for thumbnails) |
| Copy albums | + `album.read`, `album.create`, `albumAsset.create` |
| Copy shared albums | + `albumUser.create` |
| Backfill | + `asset.upload` |

`GET /api/api-keys/me` works with any key and lists its permissions, so the app can name what is missing and warn about an all-powerful key.

## Invariants added by this work

These go into `AGENTS.md` with the ticket that implements them.

1. **Account pinning.** No Google call is sent when the tab's account differs from the profile's. (GX-02, GX-08)
2. **Index binding.** No match against an index whose server or user differs from the profile's. If the user can't be read, refuse; never guess. (GX-01, GX-07)
3. **Own assets only.** An asset not owned by the indexed user never enters that index. (GX-01, GX-07)
4. **One rule set.** A matching-rule change edits `match.py`, `match.js` and the shared vectors in the same PR. (GX-06)
5. **Sharing is explicit.** Only shared-album copies are shared, only with mapped profiles, only after a per-album confirm. Never a shared link. (GX-17)
6. **Own key for own data.** Every Immich write uses the key of the profile whose photos it handles. (GX-15, GX-17, GX-20)
7. Everything in `AGENTS.md` today still holds: default keep, Trash only, 25 per batch, typed count, no trashing from shared albums, trash and download plans can't be swapped.

## Isolation matrix

Run against mock servers: two Google accounts, two Immich users with partner sharing on, and a second Immich server (GX-10).

| # | Situation | Must happen | Guard from |
|---|---|---|---|
| 1 | Alice's profile, only Bob's tab open | Refuses; zero calls sent | GX-08 |
| 2 | The tab reloads as another account mid-run | Pauses before the next call | GX-08 |
| 3 | Bob's asset visible to Alice through partner sharing | Keep | GX-01, GX-07 |
| 4 | Bob's key entered in Alice's profile | Refused | GX-09 |
| 5 | The only copy is in Bob's account, opt-in off / on | Keep as `other_account` / trash | GX-03, GX-06 |
| 6 | Alice's profile is deleted | Bob's data and logs unchanged | GX-09 |
| 7 | The app is open in two tabs | The second can't start a job | GX-11 |
| 8 | Two Google accounts, one Immich account | One index; separate plans and logs | GX-09, GX-11 |
| 9 | Alice's plan or log loaded under Bob | Refused | GX-13 |
| 10 | A shared album with an outsider in it | Copied for family only; nothing trashed | GX-13, GX-17 |

## Order for a family

Everyone finishes backfill and album copy **before anyone trashes**. Trashing takes an item out of its Google albums, and a partner who relied on partner sharing loses sight of it. The app warns about both; it does not block.

## Risks

| Risk | Handling |
|---|---|
| Google changes its internal endpoints | Parsers throw on unexpected shapes; a read-only self-check runs before every trash job and blocks it on failure. The userscript stays as a fallback |
| A porting bug trashes the wrong photo | Shared vectors, differential fuzz, real-data parity (GX-14), live re-check on both sides; 60 days in Trash |
| Two accounts get mixed up | Identities are read, not typed; separate databases; the matrix above |
| A shared-album copy exposes private photos | Dry-run preview of who gains access; per-album confirm; maintainer signs off GX-17 |
| Stores reject the extension | GitHub releases and a signed self-hosted Firefox build remain |

## Publishing (Wave 6, not ticketed yet)

Firefox, then Chrome, then Edge with the Chrome package. Write these tickets after the GX-14 pilot. Known needs: neutral name, icons, screenshots, hosted privacy policy, permission justifications, reviewer notes with a demo video, a decision on Mozilla's `data_collection_permissions` (metadata and keys go only to the user's own server), and Mozilla's rule that user data travels securely, which the plain-`http` LAN case has to answer.

## Spike results

Filled in by GX-05.

| Check | Chromium | Firefox |
|---|---|---|
| 1. Session tokens readable | | |
| 2. One page listed for `/u/0` and `/u/1`, each with its own account | | |
| 3. `?authuser=<email>` opens the right account | | |
| 4. Immich reachable on LAN `http://` and on `https://` | | |
| 5. Wrong `expectAccount` refused | | |
