# GX-07: Immich client and per-owner index

**Status:** TODO · **Wave:** 2 · **Depends on:** GX-06, GX-09 · **Size:** M · **Risk:** H

## Goal
The app can build and refresh one Immich account's index, with the same owner rules as GX-01.

## Files
`extension/lib/immich.js`, `tests/js/immich.test.js`

## Interface
```js
request(conn, method, path, body, { perm, retries }) → json      // conn: { url, key }
whoami(conn) → { id, name }
keyPermissions(conn) → string[]
refreshIndex(conn, expectUserId, onProgress) → { count, skippedOtherOwner, indexedAt }
loadIndex(server, userId) → { index, indexedAt }                 // through match.buildIndex
getAsset(conn, id) → row | null                                  // null on 404 or no access
hostPattern(url) → "http://immich.local/*"                       // no port
```

## Tasks
1. Port `iter_pages`: cursor first, page numbers for older servers, abort on a repeated continuation or an empty page that continues, warn on a full last page.
2. Owner rules as in GX-01: skip other or missing `ownerId`, count them, refuse if `whoami` differs from `expectUserId`.
3. Write a refresh into a staging store and swap at the end. An interrupted refresh leaves the previous index and its date intact.
4. Accept pasted URLs with a trailing slash, `/api`, or a path; store one normalised form. Refuse URLs with credentials in them.
5. Errors a person can act on: 401 wrong key, 403 names the missing permission, 413 proxy body limit, unreachable (is this computer on the home network?), certificate problem, permission for the host not granted.
6. Warn on plain `http://` to a public address.
7. Refuse redirects (`fetch` with `redirect: 'error'`), so the key is never sent to another host.

## Guards
- `ownerId` differs or is missing → not indexed
- `whoami` ≠ expected user → refuse
- interrupted refresh → old index stays, and is not marked fresh
- a redirect is refused; the key never reaches another host

## Acceptance
- [ ] Paging tests mirror the Python ones, including repeat and empty-page aborts.
- [ ] Partner assets never reach `loadIndex`.
- [ ] No error, log line or thrown object contains the key.

## Do not
Add album or upload calls. Later tickets build them on `request`.

## Verify
The gate.
