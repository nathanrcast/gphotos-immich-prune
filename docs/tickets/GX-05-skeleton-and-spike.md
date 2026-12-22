# GX-05: Extension skeleton and two-account spike — go/no-go

**Status:** TODO · **Wave:** 1 · **Depends on:** GX-01, GX-02 · **Size:** M · **Risk:** – · **[HUMAN]**

## Goal
Prove on real accounts, in Chromium and Firefox, that one extension can talk to two Google accounts and to an Immich server on a home network. Everything here is read-only.

## Files
`extension/{manifest.json,package.json,popup.html,popup.js,app.html,app.js,app.css}`, `extension/content/{page-tokens,relay}.js`, `extension/icons/`, `scripts/build-extension.py` (new), `docs/extension_plan.md` (§ Spike results), `.github/workflows/ci.yml`, `.gitignore`

## Tasks
1. Manifest, one file for both browsers:

   ```json
   {
     "manifest_version": 3,
     "permissions": ["storage"],
     "host_permissions": ["https://photos.google.com/*"],
     "optional_host_permissions": ["http://*/*", "https://*/*"],
     "action": { "default_popup": "popup.html" },
     "content_security_policy": { "extension_pages": "script-src 'self'; object-src 'self'" },
     "content_scripts": [
       { "matches": ["https://photos.google.com/*"], "js": ["content/page-tokens.js"], "world": "MAIN", "run_at": "document_idle" },
       { "matches": ["https://photos.google.com/*"], "js": ["content/relay.js"], "run_at": "document_idle" }
     ],
     "browser_specific_settings": { "gecko": { "id": "<fixed id>", "strict_min_version": "140.0", "data_collection_permissions": { "required": ["none"] } } }
   }
   ```

   Add name, version, icons and `minimum_chrome_version`. The name is a working title.
2. `page-tokens.js` answers a request event with a **JSON string** of the fields `readTokens()` uses today. Strings cross the MAIN/ISOLATED boundary in Firefox without wrapper problems. If MAIN is unreliable, try reading the inline script text from the relay, and record which one works.
3. `relay.js`: operations `hello` (account and RPC path only, never tokens) and `library` (one page of 5). Each takes `expectAccount`.
4. `app.html`: list connected tabs with their account; an Immich URL and key field; one **Check** button that runs the five checks and prints a table to copy. No filenames or keys in the table.
5. Request the Immich host permission as the **first** thing in the click handler. An `await` before it loses the user gesture in Firefox.
6. `build-extension.py` (stdlib): copies `extension/` without `package.json` into a versioned zip in `dist/`.

## The five checks
1. Session tokens are readable.
2. One page lists for `/u/0` **and** `/u/1`, each reporting its own account and its own RPC path (`eptZe` should start with `/u/1/` for the second).
3. `https://photos.google.com/?authuser=<email>` opens the right account's tab.
4. Immich answers `GET /api/users/me` on a LAN `http://` address and on an `https://` address.
5. A wrong `expectAccount` is refused and nothing is sent.

Also note: does a content-script `fetch` work in Firefox, or is `content.fetch` needed? Do calls still work from a Firefox container tab?

## Acceptance
- [ ] `web-ext lint` has no errors (enable the CI step).
- [ ] **[HUMAN]** All five checks filled in for both browsers in `docs/extension_plan.md`.
- [ ] **Go/no-go recorded.** If check 1, 2 or 4 fails in *both* browsers, stop here. If it fails in one, continue with the other and note it.

## Do not
Add write operations, storage of keys, or styling.

## Verify
Chromium: `chrome://extensions` → Developer mode → Load unpacked → `extension/`. Firefox: `about:debugging` → This Firefox → Load Temporary Add-on. Any Chromium build works, including a Chrome for Testing left by Playwright; if Google refuses to sign in there, use ordinary Chrome.
