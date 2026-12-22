import argparse
import contextlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

from . import albums, immich, match, report, store

DEFAULT_DB = os.path.join(".cache", "prune.db")


def _open(path):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    return store.connect(path)


def _parse_date(text, end=False):
    dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    ms = int(dt.timestamp() * 1000)
    return ms + 86_400_000 if end else ms


def _load_inventories(paths):
    records, accounts, seen = [], set(), set()
    for p in paths:
        with open(p) as fh:
            inv = json.load(fh)
        if inv.get("account"):
            accounts.add(inv["account"])
        for r in inv.get("records", []):
            if r.get("mediaKey") not in seen:
                seen.add(r.get("mediaKey"))
                records.append(r)
    if len(accounts) > 1:
        raise SystemExit("inventories are from different Google accounts; match them separately")
    return records, (accounts.pop() if accounts else None)


def cmd_index(args):
    db = _open(args.db)
    n = immich.refresh_index(db)
    print(f"Immich index: {n} assets of {_owner_label(db)} in {args.db}")


def _owner_label(db):
    o = store.index_owner(db)
    return f"{o['userName'] or '(unnamed)'} (user {o['userId']}) on {store.get_meta(db, 'immich_server')}"


def _ensure_index(db, args):
    """Refresh or reuse the cache; return the (server, user id, indexed_at) that was verified."""
    indexed_at = store.get_meta(db, "immich_indexed_at")
    built_for = (store.get_meta(db, "immich_server"), store.get_meta(db, "immich_user_id"))
    url, key = immich.env_config()
    if bool(url) != bool(key):
        missing = "IMMICH_API_KEY" if url else "IMMICH_URL"
        raise immich.ImmichError(f"{missing} is not set; set both IMMICH_URL and IMMICH_API_KEY, "
                                 "or neither to reuse a fresh index offline")
    # A refused or failed user lookup ends the run; it never falls back to the cache.
    current = (immich.normalise_url(url), immich.whoami(url, key)[0]) if url else None
    if args.refresh_index:
        why = "forced by --refresh-index"
    elif store.immich_count(db) == 0:
        why = "index was empty"
    elif not all(built_for):
        why = "index has no recorded owner"
    elif current and current != built_for:
        why = f"index belongs to {_owner_label(db)}, not to this key's user and server"
    elif immich.index_is_stale(indexed_at, args.max_index_age):
        age = immich.index_age_hours(indexed_at)
        why = "index timestamp missing" if age is None else f"index is {age:.1f} h old (limit {args.max_index_age:g} h)"
    else:
        why = None
    if why:
        immich.refresh_index(db)
        indexed_at = store.get_meta(db, "immich_indexed_at")
        print(f"Immich index refreshed ({why}); indexed at {indexed_at}, {_owner_label(db)}")
    else:
        offline = "" if current else " (offline: not checked against a key)"
        print(f"Immich index reused{offline}: indexed at {indexed_at}, {immich.index_age_hours(indexed_at):.1f} h old, "
              f"{_owner_label(db)}")
    return (*(current or built_for), indexed_at)


@contextlib.contextmanager
def _reading(db, verified):
    """One read transaction over the verified index, so no other run can swap it between lookups."""
    db.execute("BEGIN")
    try:
        now = tuple(store.get_meta(db, k) for k in ("immich_server", "immich_user_id", "immich_indexed_at"))
        if now != verified:
            raise immich.ImmichError("another run changed the index while this one was using it; run again")
        yield store.index_owner(db)
    finally:
        db.rollback()


def _scope_filter(records, args):
    scope = {}
    if args.year:
        records = [r for r in records if match.year_of(r) == args.year]
        scope = {"year": args.year}
    elif args.date_from or args.date_to:
        lo = _parse_date(args.date_from) if args.date_from else None
        hi = _parse_date(args.date_to, end=True) if args.date_to else None
        records = [r for r in records if r.get("timestamp") is not None
                   and (lo is None or r["timestamp"] >= lo) and (hi is None or r["timestamp"] < hi)]
        scope = {"from": args.date_from, "to": args.date_to}
    if not records:
        raise SystemExit("no inventory records in scope")
    return records, scope


def cmd_match(args):
    db = _open(args.db)
    verified = _ensure_index(db, args)
    records, account = _load_inventories(args.inventory)
    records, scope = _scope_filter(records, args)
    opts = match.Options(
        date_tolerance_ms=match.parse_tolerance(args.date_tolerance) if args.date_tolerance else 0,
        exact_checksum=args.exact_checksum, only_quota=args.only_quota,
    )
    with _reading(db, verified) as owner:
        decisions = match.decide(db, records, opts)
        label, count = _owner_label(db), store.immich_count(db)
    db.execute("DELETE FROM decisions")
    for d in decisions:
        db.execute("INSERT OR REPLACE INTO decisions VALUES (?,?,?)", (d.media_key, d.year, json.dumps(d.as_dict())))
    store.set_meta(db, "decisions_owner", label)
    db.commit()
    os.makedirs(args.out, exist_ok=True)
    header = (f"Immich index owner: {label}\n"
              f"Immich assets: {count} (indexed {verified[2]})  Google items: {len(records)}  (dry run: nothing was changed)\n")
    print(report.write_outputs(decisions, args.out, header))
    path = report.write_plan(decisions, records, account, scope, args.out, owner)
    print(f"plan: {path}  (load it in the userscript to trash; review report.csv and sample.csv first)")


def cmd_missing(args):
    db = _open(args.db)
    verified = _ensure_index(db, args)
    records, account = _load_inventories(args.inventory)
    records, scope = _scope_filter(records, args)
    if not args.include_not_owned:
        records = [r for r in records if r.get("isOwned") is True]
    with _reading(db, verified) as owner:
        missing = [r for r in records if not match.in_immich(db, r)]
    os.makedirs(args.out, exist_ok=True)
    path, text = report.write_missing(missing, account, scope, args.out, owner)
    print(f"Google items in scope: {len(records)}  missing from Immich: {len(missing)}")
    print(text)
    print(f"plan: {path}  (download plan only: the userscript's \"Download from plan\" reads it; it cannot trash)")


def cmd_albums(args):
    db = _open(args.db)
    found, account = albums.load(args.albums)
    if args.inventory:
        records, inv_account = _load_inventories(args.inventory)
        if inv_account and account and inv_account != account:
            raise SystemExit("the inventory and the album export are from different Google accounts")
        albums.fill_from_inventory(found, records)
    api = albums.Api()
    verified = _ensure_index(db, args)
    existing = api.owned_albums()
    with _reading(db, verified) as owner:
        plans = albums.build(db, found, existing, args.only, args.exclude)
    print(albums.write_report(plans, args.out))
    missing = albums.missing_records(plans)
    path, _ = report.write_missing(missing, account, {"albums": True}, args.out, owner)
    print(f"details: {os.path.join(args.out, 'albums.csv')}, album-items.csv")
    if missing:
        print(f"{len(missing)} album item(s) are not in Immich: download them with {path}, import, then re-run")
    if not args.apply:
        print("dry run: nothing was changed; add --apply to create albums and add photos in Immich")
        return
    print("applying to Immich:")
    failed = albums.apply(db, plans, api)
    if failed:
        raise immich.ImmichError(f"{failed} item(s) could not be added; re-run with --refresh-index")


def cmd_report(args):
    db = _open(args.db)
    rows = db.execute("SELECT data FROM decisions").fetchall()
    if not rows:
        raise SystemExit("no stored decisions; run `match` first")
    decisions = [match.Decision(**json.loads(r[0])) for r in rows]
    if args.year:
        decisions = [d for d in decisions if d.year == args.year]
    owner = store.get_meta(db, "decisions_owner")
    if owner:
        header = f"Immich index owner: {owner}\n"
    else:
        header = ("Immich index owner: not recorded (decisions from an earlier version, which may rest on a "
                  "partner's copy); re-run `match`\n")
    print(report.write_outputs(decisions, args.out, header))


def build_parser():
    p = argparse.ArgumentParser(prog="gphotos-immich-prune",
                                description="Match a Google Photos inventory against Immich; write a dry-run report and trash plan.")
    p.add_argument("--db", default=DEFAULT_DB, help="sqlite cache (default %(default)s)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("index", help="page all Immich assets into the cache (needs IMMICH_URL, IMMICH_API_KEY)")
    s.set_defaults(fn=cmd_index)

    s = sub.add_parser("match", help="dry run: decide per item, write report.csv, summary.txt, sample.csv, plan.json")
    s.add_argument("inventory", nargs="+", help="google-inventory JSON file(s) from the userscript")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--year", type=int, help="only items whose local capture year is this")
    g.add_argument("--from", dest="date_from", help="YYYY-MM-DD (inclusive)")
    s.add_argument("--to", dest="date_to", help="YYYY-MM-DD (inclusive); with --from")
    s.add_argument("--date-tolerance", help="opt in: also trash same name+dimensions within this date gap (e.g. 1d)")
    s.add_argument("--exact-checksum", action="store_true",
                   help="enable the dedupKey==SHA-1 tier (only after the probe confirmed it)")
    s.add_argument("--only-quota", action="store_true", help="plan only items that free Google quota")
    s.add_argument("--refresh-index", action="store_true", help="re-page Immich before matching")
    s.add_argument("--max-index-age", type=float, default=6.0, metavar="HOURS",
                   help="re-page Immich automatically when the cached index is older than this (default %(default)s)")
    s.add_argument("--out", default=".", help="output directory (default: current)")
    s.set_defaults(fn=cmd_match)

    s = sub.add_parser("missing", help="list Google items Immich lacks; write download-plan.json and missing.csv")
    s.add_argument("inventory", nargs="+", help="google-inventory JSON file(s) from the userscript")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--year", type=int, help="only items whose local capture year is this")
    g.add_argument("--from", dest="date_from", help="YYYY-MM-DD (inclusive)")
    s.add_argument("--to", dest="date_to", help="YYYY-MM-DD (inclusive); with --from")
    s.add_argument("--include-not-owned", action="store_true", help="also include items not owned by this account")
    s.add_argument("--refresh-index", action="store_true", help="re-page Immich before matching")
    s.add_argument("--max-index-age", type=float, default=6.0, metavar="HOURS",
                   help="re-page Immich automatically when the cached index is older than this (default %(default)s)")
    s.add_argument("--out", default=".", help="output directory (default: current)")
    s.set_defaults(fn=cmd_missing)

    s = sub.add_parser("albums", help="copy non-shared Google albums to Immich (dry run unless --apply)")
    s.add_argument("albums", nargs="+", help="google-albums.json from the userscript")
    s.add_argument("--inventory", nargs="+", default=[], metavar="FILE",
                   help="google-inventory JSON file(s), to fill filenames the album export lacks")
    s.add_argument("--only", action="append", default=[], metavar="TITLE", help="only this album (repeatable)")
    s.add_argument("--exclude", action="append", default=[], metavar="TITLE", help="skip this album (repeatable)")
    s.add_argument("--apply", action="store_true", help="create the albums and add the photos in Immich")
    s.add_argument("--refresh-index", action="store_true", help="re-page Immich before matching")
    s.add_argument("--max-index-age", type=float, default=6.0, metavar="HOURS",
                   help="re-page Immich automatically when the cached index is older than this (default %(default)s)")
    s.add_argument("--out", default=".", help="output directory (default: current)")
    s.set_defaults(fn=cmd_albums)

    s = sub.add_parser("report", help="re-render summary/report/sample from the last match")
    s.add_argument("--year", type=int)
    s.add_argument("--out", default=".")
    s.set_defaults(fn=cmd_report)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except sqlite3.Error as e:
        if "locked" in str(e):
            e = "it is locked by another run; wait for that to finish, then run again"
        print(f"error: cache database: {e}", file=sys.stderr)
        return 1
    except (immich.ImmichError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
