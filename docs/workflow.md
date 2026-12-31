# Ticket → PR → review → merge

One orchestrating session hands tickets to implementer agents and has a separate reviewer agent check every PR. This is a deletion tool that will hold several people's photos, so the review is stricter where a mistake can trash, expose or misfile a photo.

## Board

[`tickets/README.md`](tickets/README.md) is the board; each `tickets/GX-##-*.md` is the source of truth for its scope. If scope changes, edit the ticket in the same PR.

**Risk H** marks tickets that can trash, expose or misfile someone's photos. **[HUMAN]** marks steps only the maintainer can do, on real accounts.

## Per ticket

1. **Branch.** `gx-##-<slug>` off `main`, one worktree per ticket. Never `git stash`: it is shared between worktrees.
2. **Launch check (orchestrator).** Dependencies are merged. Compare the "Files" lists of tickets running together: no overlap, except `README.md` and `AGENTS.md`, where the later PR rebases. At most three implementers at once.
3. **Implement.** Read `AGENTS.md`, `extension_plan.md` and the ticket. Stay in scope. If the ticket conflicts with an invariant, stop and report.
4. **Gate.** Run all that apply and paste the real output into the PR:

   ```
   python3 -m unittest discover -s tests
   node --check userscript/gphotos-immich-prune.user.js
   node --test "tests/js/**/*.test.js"
   python3 tests/parity.py            # matcher changes, from GX-06 on
   node tests/e2e/run.js              # Risk H, from GX-10 on
   ```

   Plus the leak grep from `AGENTS.md` § Review focus, which must print nothing.
5. **PR.** Title `GX-##: <title>`. The body holds the acceptance list with only verified boxes ticked, the gate output, and a list of anything unverified. Live checks stay unticked as "pending maintainer". No attribution trailers.
6. **Docs in the same PR.** `README.md` if behaviour, setup or permissions changed; `AGENTS.md` for a new invariant, `docs/traps.md` for a new trap; the ticket's status line and the board.

## Review

| | Normal | Risk H |
|---|---|---|
| Reviewer effort | medium | high |
| Guard check | – | required |
| Account isolation | read the diff for it | also run the matrix rows the ticket names |
| Merge | CI green, no open findings | the same; **maintainer's OK first** for GX-13, GX-17 and GX-20 |

**Guard check.** Every Risk H ticket has a "Guards" list. In a scratch copy, the reviewer disables each guard in turn and runs the tests. At least one test must fail for each. A guard whose removal nothing notices is a finding, even when the code is right.

**Checklist, in this order.** Findings name the file, the line, and the input that triggers the problem.

1. **Writes.** Is there a new path that trashes, uploads, creates or shares? Is it reachable without its confirm?
2. **Isolation.** Can one account's data, key, tab, plan or log reach another's?
3. **Unknowns.** Does every missing, malformed or failed value still end in *keep* or *refuse*?
4. **Secrets.** Can a key, token or email reach a log, an error message, an export or a URL?
5. **Reach.** Any wider permission, new network host, or `innerHTML` fed by a filename or album title?
6. **Interruptions.** What do stop, reload and a lost response do halfway? Is a re-run safe?
7. **Public repo.** Real names, filenames, addresses or lab details in files, commits or the PR text?
8. **Docs.** Do README and AGENTS match the new behaviour?

**Rounds.** The implementer fixes findings in new commits, with no force-push during review. After two rounds with findings still open, the maintainer decides. A waived finding is written in the PR with the reason.

**Merge.** The orchestrator squash-merges, deletes the branch, removes the worktree and updates the board.

## End of a wave

1. One reviewer reads the whole wave's diff for faults that only show across tickets: a guard one ticket assumes the other has, two names for one thing, an invariant nobody implemented.
2. The full gate runs on `main`.
3. The maintainer does the wave's live check, if it has one. Results go into the ticket, without names or filenames.
4. The next wave starts after that check passes. Wave 1 is a go/no-go.

## Live runs

- Read-only first, then a pilot of 10 items, 1 album or 1 zip, then the rest.
- Every pilot covers **two** accounts. After acting on one, confirm the other is untouched.
- Each person creates their own temporary Immich key with only the listed permissions and deletes it afterwards. Keys are never pasted into a ticket, PR or chat.
