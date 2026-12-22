# GX-23: Userscript — refuse plans without a verified Immich owner

**Status:** DONE · **Wave:** 0 · **Depends on:** GX-01, GX-22 · **Size:** S · **Risk:** H

## Goal
The userscript never trashes from a plan that wasn't checked against a known Immich user, and every rule that protects a photo right before the trash call has a test.

## Context
Found in the end-of-wave review, reproduced with stubs:
- **Old plans still load.** A plan made by a CLI from before GX-01 may rest on a partner's copy. The userscript updates itself, a cloned CLI doesn't, so such plans can keep appearing. They load and trash without a warning.
- **The live re-check has no tests.** Each of its rules can be removed, and all tests still pass. The extension tickets will port this code.

## Files
`userscript/gphotos-immich-prune.user.js`, `tests/js/userscript.test.js`, `tests/js/fakes/`, `README.md`, `AGENTS.md`

## Tasks
1. `loadPlan` refuses a trash plan without a non-empty `immich.userId`. The message says to update the CLI and run `match` again.
2. On load, log whose Immich account the plan rests on (name, or user id without a name), and how many items rest on another person's copy, per `owner`.
3. The typed confirmation names that Immich account too, so a plan made with the wrong key is noticed before anything is sent. Loading a plan clears a count typed for an earlier one.
4. Tests, one per rule, for code that exists today: the five re-check rules (in a shared album, not owned, owner unknown, filename changed, `dedupKey` changed); the shared-album index in the export, including "index failed means unknown"; the 7-day plan limit; the `kind` check; Export albums leaving out shared albums.
5. README § Upgrading: update the CLI as well as the userscript; plans from an older CLI are refused.

## Guards
- plan without `immich.userId` refused
- each rule listed in task 4
- the trash call uses action 1 (move to Trash) and lists exactly the checked items

## Acceptance
- [x] A plan from the CLI before GX-01 is refused; one from the current CLI loads.
- [x] Each rule in task 4, removed on its own, fails a test.
- [x] Download plans load as before.

## Do not
Change the re-check rules, what gets trashed, batch size, pacing or payloads. If a test shows that a rule is wrong, stop and report it.

## Verify
The gate.
