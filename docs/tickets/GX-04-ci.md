# GX-04: CI and PR template

**Status:** IN REVIEW · **Wave:** 0 · **Depends on:** – · **Size:** S · **Risk:** –

## Goal
Every PR runs the gate, and every PR body carries the review checklist.

## Files
`.github/workflows/ci.yml`, `.github/pull_request_template.md`, `AGENTS.md` (§ Commands)

## Tasks
1. On `pull_request` and on pushes to `main`: Python 3.10 and the newest stable, Node 22. Run the unit tests, `node --check`, and `node --test "tests/js/**/*.test.js"` (quote the glob; it passes when there are no files yet).
2. `permissions: contents: read`. Pin actions by commit hash. No secrets.
3. Template: acceptance list, gate output, unverified items, and the eight checklist headings from `docs/workflow.md`.
4. Leave commented steps for `tests/parity.py` (GX-06), and for `web-ext lint` on `extension/` (GX-05). `web-ext` is a CI-only tool, not a repo dependency.

## Acceptance
- [ ] Green on a no-op PR; red when a unit test is broken on purpose (link the run).

## Do not
Put leak-guard patterns in the public workflow. The local hook covers that.

## Verify
`gh run list --limit 3`
