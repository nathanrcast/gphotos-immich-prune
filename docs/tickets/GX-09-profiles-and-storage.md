# GX-09: Profiles, keys and storage

**Status:** TODO · **Wave:** 2 · **Depends on:** GX-05 · **Size:** M · **Risk:** H

## Goal
Each person's settings, key, progress and logs are kept apart, and a profile can't be bound to the wrong account by accident.

## Files
`extension/lib/{profiles,keys,db}.js`, `tests/js/{profiles,db}.test.js`, `tests/js/fakes/idb.js` (extend GX-02's)

## Interface
```js
db.main()   db.google(profileId)   db.immich(server, userId)        // each: get, all, putMany, delete, clear, tx
profiles.list()   profiles.create({ label, googleAccount, immichUrl, immichUser })   profiles.update(id, patch)   profiles.remove(id)
profiles.others(id) → [{ profile, accepted }]
keys.get(id)   keys.set(id, key, { remember })   keys.forget(id)
```

## Tasks
1. The three databases from `extension_plan.md` § Storage. `putMany` and `tx` reject on abort, so a full disk is never mistaken for success.
2. `create` takes identities **already read** from the tab and from `/api/users/me`; there is no free-text account field. Refuse a Google account that already has a profile (case-insensitive). If another profile already has the same Immich user, refuse unless the caller passes an explicit confirmation; the app must ask before creating it ("is this the same person?"), as the CLI requires `same_immich_as`. Confirmed profiles form one group, and a confirmation never covers two different users.
3. `update` can change the label, options and `acceptFrom`, not the bound accounts. `acceptFrom` rejects the profile itself and unknown ids. Removing a profile removes it from every `acceptFrom`.
4. `keys.set` requires `whoami` to return the bound user; the check is passed in as a function, so this ticket doesn't depend on GX-07.
5. Keys: `storage.session` by default; `remember` writes to `gip-main`. Never `storage.local` or `storage.sync`.
6. `remove`: deletes `gip-g-<id>` and the key. The Immich index goes only if no other profile uses it. Offers the trash log first if it has entries.
7. Export and import of settings without keys, for setting up a second computer.

## Guards
- duplicate Google account
- key resolves to another user
- a second profile on one Immich user needs explicit confirmation
- bound accounts can't be edited
- shared index survives while another profile needs it

## Acceptance
- [ ] Matrix rows 4, 6 and 8 as unit tests.
- [ ] After removing Alice, a full dump of Bob's databases is identical.
- [ ] No key in `storage.local`, in the settings export or in any thrown error.

## Do not
Build UI (GX-12).

## Verify
The gate.
