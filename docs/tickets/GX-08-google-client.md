# GX-08: Google client — relay, pacing, account pinning

**Status:** TODO · **Wave:** 2 · **Depends on:** GX-05 · **Size:** L · **Risk:** H

## Goal
The app can make every Google call the project needs, slowly and in order, and only ever as the intended account.

## Files
`extension/content/{page-tokens,relay}.js`, `extension/lib/{google,google-parse,pacer,pacer-worker}.js`, `tests/js/{google,google-parse,relay}.test.js`, `THIRD_PARTY_NOTICES`, `AGENTS.md`

## Interface
```js
tabs() → [{ tabId, account, path }]
openTab(account)                                   // ?authuser=
client(account, { onLog, shouldStop }) → { library, albums, albumItems, links, bulkInfo, itemExt, trash, zipToken, zipStatus }
// errors: NoTab, AccountMismatch, AuthError, RpcRejected, ShapeError, Stopped
```

## Tasks
1. Relay: all nine operations now, so later tickets don't touch `content/`. Payload shapes come from the userscript's `api` object. The relay builds them from plain arguments, validates the arguments, and rejects unknown operations.
2. `trash` in the relay: action hard-coded to 1, 1 to 25 non-empty string keys, otherwise reject.
3. For every call: read tokens, compare the account with `expectAccount`, then send. Return status, text and account. **Tokens never leave the relay.** Accept messages only from this extension (`sender.id`).
4. Port `rpc` and `backoff`: serial queue, 350–750 ms jitter, exponential on 429/5xx and network errors, `RpcRejected` codes. The queue is global, so two accounts never run in parallel.
5. Auth failure: reload the tab once, wait for `hello`, compare the account again, resume. A second failure within five minutes pauses the job.
6. `trash` follows the rules GX-22 set for the userscript: the caller saves the items as `unknown` before the send; after a network error, timeout, 5xx, unreadable reply or an unclear error code the outcome is unknown, and nothing is sent again without a re-check. Only codes 3, 5, 7, 9 and 16 mean "not done" (unverified live). Check `shouldStop` right before the send, so Stop pressed during the wait or the log write sends nothing more; the userscript still sends that one call.
7. `pacer-worker.js` runs the timers, so hidden tabs don't stall or rush.
8. `google-parse.js`: port the parsers. Required fields are checked, and an unexpected shape throws `ShapeError` naming the operation and position, **without** the content. Optional fields become `null`, never a default that could allow trash.

## Guards
- account compared before every send, including after a reload
- `trash` batch limit and fixed action
- unknown operation or foreign sender rejected
- Stop checked right before a `trash` send
- `ShapeError` instead of `undefined` for: `dedupKey`, `mediaKey`, `isShared`, `itemExt` albums and source code

## Acceptance
- [ ] The account changes between two calls: the second is never sent, and the job pauses.
- [ ] No tab for the account: `NoTab`, zero calls.
- [ ] A lost response to `trash` is **not** retried blindly. The caller learns that the outcome is unknown and re-checks.
- [ ] Parser tests use synthetic data only.
- [ ] AGENTS: invariant 1 of `extension_plan.md`.

## Do not
Add a generic "call this RPC" operation, or any delete or empty-trash call.

## Verify
The gate. Then the GX-05 **Check** button still passes for both accounts.
