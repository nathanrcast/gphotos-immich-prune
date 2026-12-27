import argparse
import contextlib
import json
import os
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone

from . import albums, immich, match, profiles, report, store

DEFAULT_DB = os.path.join(".cache", "prune.db")
MAX_EXPORT_AGE_MS = 7 * 86_400_000


_opened = []


def _open(path):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    db = store.connect(path)
    _opened.append(db)
    return db


def _parse_date(text, end=False):
    dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    ms = int(dt.timestamp() * 1000)
    return ms + 86_400_000 if end else ms


def _check_account(account, prof, what):
    if prof and str(account or "").casefold() != prof.google.casefold():
        raise SystemExit(f"{what} is not from the Google account of profile {prof.name}; refusing")


def _load_inventories(paths, prof=None):
    records, accounts, seen = [], set(), set()
    for p in paths:
        with open(p) as fh:
            inv = json.load(fh)
        _check_account(inv.get("account"), prof, p)
        if inv.get("account"):
            accounts.add(inv["account"])
        for r in inv.get("records", []):
            if r.get("mediaKey") not in seen:
                seen.add(r.get("mediaKey"))
                records.append(r)
    if len(accounts) > 1:
        raise SystemExit("inventories are from different Google accounts; match them separately")
    return records, (accounts.pop() if accounts else None)


def _export_age(paths):
    """(oldest `exportedAt` of the inventories, or None if one lacks it; warnings)."""
    stamps, warnings = [], []
    now = datetime.now(timezone.utc).timestamp() * 1000
    for path in paths:
        with open(path) as fh:
            value = json.load(fh).get("exportedAt")
        ms = store._parse_iso_ms(value)
        if ms is None:
            warnings.append(f"WARNING: {path} has no export date; it may be stale. Export again before trashing.")
        else:
            stamps.append((ms, value))
            if now - ms > MAX_EXPORT_AGE_MS:
                warnings.append(f"WARNING: {path} was exported more than 7 days ago ({value}); albums and sharing "
                                "may have changed. Export again before trashing.")
    return (min(stamps)[1] if len(stamps) == len(paths) else None), warnings


def _setup(args):
    """Resolve --profile: fill in the cache and output paths; return (profile, all profiles)."""
    if args.profile is None:
        if args.profiles is not None:
            raise ValueError("--profiles needs --profile NAME")
        if args.db is None:
            args.db = DEFAULT_DB
        if getattr(args, "out", None) is None:
            args.out = "."
        return None, {}
    if args.db is not None:
        raise ValueError("--db can't be combined with --profile: a profile has its own cache")
    everyone = profiles.load(args.profiles or profiles.FILE)
    prof = profiles.get(everyone, args.profile)
    args.db = prof.db_path
    if getattr(args, "out", None) is None:
        args.out = prof.out_dir
    ignored = [v for v in ("IMMICH_URL", "IMMICH_API_KEY") if v != prof.key_env and os.environ.get(v, "").strip()]
    if ignored:
        print(f"note: {' and '.join(ignored)} ignored: with --profile, the URL comes from the profile "
              f"and the key from {prof.key_label}")
    return prof, everyone


def _connection(prof):
    """(url, key), both empty when offline. A profile's key only ever goes with that profile's URL."""
    if prof:
        key = prof.key()
        return (prof.immich_url, key) if key else ("", "")
    url, key = immich.env_config()
    if bool(url) != bool(key):
        missing = "IMMICH_API_KEY" if url else "IMMICH_URL"
        raise immich.ImmichError(f"{missing} is not set; set both IMMICH_URL and IMMICH_API_KEY, "
                                 "or neither to reuse a fresh index offline")
    return url, key


class _Family:
    """What one command knows about the profiles. Each URL and key is asked for its user only once."""

    def __init__(self, prof, everyone, keys_of=(), binds=()):
        self.everyone, self.asked = everyone, {}
        # An unreadable cache of an account this run accepts is an error (linked ones are, whatever is listed).
        self.needed = set(prof.accept_from) if prof else set()
        # Before one of the caches in `binds` is bound, every key that is set is compared.
        first = any(profiles.cached_user(p) is None for p in binds)
        self.seen = {}
        for p in everyone.values() if first else keys_of:
            failed = None
            if first and p is not prof:
                failed = lambda e, name=p.name: print(f"note: couldn't ask which Immich user {name}'s key belongs "
                                                      f"to, so it wasn't compared: {e}")

            def ask(url, key, p=p):
                if p is not prof and (url, key) not in self.asked:
                    print(f"asking {p.name}'s server which Immich user the key belongs to", flush=True)
                return self.ask(url, key)

            self.seen[p.name] = profiles.resolve_user(p, ask, failed)

    def ask(self, url, key):
        """`immich.whoami`, remembering the answer or the failure."""
        if (url, key) not in self.asked:
            try:
                self.asked[url, key] = immich.whoami(url, key), None
            except (immich.ImmichError, ValueError, OSError) as e:
                self.asked[url, key] = None, e
        user, error = self.asked[url, key]
        if error:
            raise error
        return user


def _guard(db, prof, user, family):
    """Every reason not to use, or to bind, a profile's cache with this Immich user, given as (id, name)."""
    profiles.check_google(prof, store.get_meta(db, "google_account"))
    if user[0]:
        immich.check_pinned(db, user[0])
    profiles.check_shared_user(prof, user, family.everyone, family.seen, family.needed,
                               lambda text: print(f"note: {text}"))


def _announce(db, prof, was_bound):
    if not was_bound:
        name = store.get_meta(db, "immich_user_name") or "(unnamed)"
        print(f"profile {prof.name} is now bound to Immich user {name} (user {store.get_meta(db, 'immich_user_id')})")


def cmd_index(args):
    prof, everyone = _setup(args)
    db = _open(args.db)
    if prof:
        url, key = _connection(prof)
        if not key:
            raise immich.ImmichError(f"{prof.key_label} is not set")
        family = _Family(prof, everyone, binds=[prof])
        _guard(db, prof, family.ask(url, key), family)
        was_bound = store.get_meta(db, "immich_user_id")
        n = immich.refresh_index(db, config=(url, key), pinned=True)
        _announce(db, prof, was_bound)
    else:
        n = immich.refresh_index(db)
    print(f"Immich index: {n} assets of {_owner_label(db)} in {args.db}")


def _owner_label(db):
    o = store.index_owner(db)
    return f"{o['userName'] or '(unnamed)'} (user {o['userId']}) on {store.get_meta(db, 'immich_server')}"


def _ensure_index(db, args, prof=None, family=None):
    """Refresh or reuse the cache; return the (server, user id, indexed_at) that was verified."""
    indexed_at = store.get_meta(db, "immich_indexed_at")
    built_for = (store.get_meta(db, "immich_server"), store.get_meta(db, "immich_user_id"))
    url, key = _connection(prof)
    tag = f"[{prof.name}] " if prof else ""
    # A refused or failed user lookup ends the run; it never falls back to the cache.
    # A profile's own URL and key: an answer already read with them in this run is the same one.
    user = (family.ask if prof else immich.whoami)(url, key) if url else None
    current = (immich.normalise_url(url), user[0]) if url else None
    if prof:
        _guard(db, prof, user or (built_for[1], store.get_meta(db, "immich_user_name")), family)
    if args.refresh_index:
        why = "forced by --refresh-index"
    elif store.immich_count(db) == 0:
        why = "index was empty"
    elif not all(built_for):
        why = "index has no recorded owner"
    elif current and current != built_for:
        why = f"index belongs to {_owner_label(db)}, not to this key's user and server"
    elif prof and not current and built_for[0] != immich.normalise_url(prof.immich_url):
        why = "index was built from another server than the profile's"
    elif immich.index_is_stale(indexed_at, args.max_index_age):
        age = immich.index_age_hours(indexed_at)
        why = "index timestamp missing" if age is None else f"index is {age:.1f} h old (limit {args.max_index_age:g} h)"
    else:
        why = None
    if why:
        if prof:
            if not current:
                raise immich.ImmichError(f"{prof.key_label} is not set, and the cached index can't be used: {why}")
            immich.refresh_index(db, config=(url, key), pinned=True)
        else:
            immich.refresh_index(db)
        indexed_at = store.get_meta(db, "immich_indexed_at")
        print(f"{tag}Immich index refreshed ({why}); indexed at {indexed_at}, {_owner_label(db)}")
        if prof:
            _announce(db, prof, built_for[1])
    else:
        offline = "" if current else " (offline: not checked against a key)"
        print(f"{tag}Immich index reused{offline}: indexed at {indexed_at}, {immich.index_age_hours(indexed_at):.1f} h old, "
              f"{_owner_label(db)}")
    return (*(current or built_for), indexed_at)


def _others(args, prof, family, accepted_only=False):
    """Open the other profiles' indexes, each with its own key: ([(match.Other, verified)], skipped names)."""
    found, skipped = [], []
    for p, accepted in profiles.others(family.everyone, prof) if prof else ():
        if accepted_only and not accepted:
            continue
        try:
            db = _open(p.db_path)
            verified = _ensure_index(db, args, p, family)
        except (immich.ImmichError, ValueError, OSError, sqlite3.Error) as e:
            if accepted:
                raise immich.ImmichError(f"copies from {p.name} are accepted (accept_from), "
                                         f"but that account's index can't be used: {e}") from None
            print(f"note: {p.name}'s account was not checked (not in accept_from): {e}")
            skipped.append(p.name)
            continue
        found.append((match.Other(p.name, db, accepted), verified))
    return found, skipped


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


@contextlib.contextmanager
def _reading_all(db, verified, others):
    """`_reading` for the person's own index and every other one, held together; yields the own owner."""
    with contextlib.ExitStack() as held:
        owner = held.enter_context(_reading(db, verified))
        for other, seen in others:
            held.enter_context(_reading(other.db, seen))
        yield owner


def _refuse_profiled(args, paths):
    """Without --profile, a listed person's export would be matched against whatever IMMICH_* names."""
    if args.profile is not None or not os.path.lexists(profiles.FILE):
        return
    listed = {p.google.casefold(): p.name for p in profiles.load(profiles.FILE).values()}
    for path in paths:
        with open(path) as fh:
            account = json.load(fh).get("account")
        name = listed.get(str(account or "").casefold())
        if name:
            raise SystemExit(f"{profiles.FILE} lists the Google account of {path} under profile {name}; "
                             f"add --profile {name}")


def _scope_filter(records, args):
    scope = {}
    if args.year:
        records = [r for r in records if match.year_of(r) == args.year]
        scope = {"year": args.year}
    elif args.date_from or args.date_to:
        lo = _parse_date(args.date_from) if args.date_from else None
        hi = _parse_date(args.date_to, end=True) if args.date_to else None
        records = [r for r in records if (ms := match.local_ms(r)) is not None
                   and (lo is None or ms >= lo) and (hi is None or ms < hi)]
        scope = {"from": args.date_from, "to": args.date_to}
    if not records:
        raise SystemExit("no inventory records in scope")
    return records, scope


def cmd_match(args):
    prof, everyone = _setup(args)
    _refuse_profiled(args, args.inventory)
    db = _open(args.db)
    family = _Family(prof, everyone, everyone.values(), [prof] if prof else [])
    verified = _ensure_index(db, args, prof, family)
    records, account = _load_inventories(args.inventory, prof)
    loaded = records
    records, scope = _scope_filter(loaded, args)
    scoped = {id(r) for r in records}
    unscoped = [r for r in loaded if id(r) not in scoped]
    exported_at, warnings = _export_age(args.inventory)
    nameless = sum(not store.name_key(r.get("fileName")) for r in loaded)
    if args.date_tolerance and nameless:
        warnings.append(f"WARNING: {nameless} record(s) have no filename; with --date-tolerance each one keeps every "
                        "Immich asset within that window of its time.")
    if prof:
        profiles.bind_google(db, prof)
    opts = match.Options(
        date_tolerance_ms=match.parse_tolerance(args.date_tolerance) if args.date_tolerance else 0,
        exact_checksum=args.exact_checksum, only_quota=args.only_quota,
    )
    others, skipped = _others(args, prof, family)
    with _reading_all(db, verified, others) as owner:
        decisions = match.decide(db, records, opts, [o for o, _ in others], unscoped)
        label, count = _owner_label(db), store.immich_count(db)
        if prof and not prof.key():
            label += " (offline: not checked against a key)"
        extra = []
        for o, seen in others:
            what = "copies accepted from" if o.accepted else "checked, not accepted:"
            unchecked = "" if everyone[o.label].key() else " (offline: not checked against a key)"
            extra.append(f"{what} {o.label} = {_owner_label(o.db)}, indexed {seen[2]}{unchecked}")
        extra += [f"not checked: {name}" for name in skipped]
    db.execute("DELETE FROM decisions")
    for d in decisions:
        db.execute("INSERT OR REPLACE INTO decisions VALUES (?,?,?)", (d.media_key, d.year, json.dumps(d.as_dict())))
    store.set_meta(db, "decisions_owner", "; ".join([label, *extra]))
    db.commit()
    os.makedirs(args.out, exist_ok=True)
    header = (f"Immich index owner: {label}\n" + "".join(f"  {line}\n" for line in extra) +
              f"Immich assets: {count} (indexed {verified[2]})  Google items: {len(records)}  (dry run: nothing was changed)\n")
    print(report.write_outputs(decisions, args.out, header))
    path = report.write_plan(decisions, records, account, scope, args.out, owner, exported_at)
    print(f"plan: {path}  (load it in the userscript to trash; review report.csv and sample.csv first)")
    for warning in warnings:
        print(warning, file=sys.stderr)


def cmd_missing(args):
    prof, everyone = _setup(args)
    _refuse_profiled(args, args.inventory)
    db = _open(args.db)
    read = [prof, *(everyone[n] for n in prof.accept_from)] if prof else []
    family = _Family(prof, everyone, read, read)
    verified = _ensure_index(db, args, prof, family)
    records, account = _load_inventories(args.inventory, prof)
    records, scope = _scope_filter(records, args)
    if prof:
        profiles.bind_google(db, prof)
    if not args.include_not_owned:
        records = [r for r in records if r.get("isOwned") is True]
    others, _ = _others(args, prof, family, accepted_only=True)
    missing, covered = [], Counter()
    with _reading_all(db, verified, others) as owner:
        for r in records:
            if match.in_immich(db, r):
                continue
            holder = next((o.label for o, _ in others if match.holds_copy(o.db, r)), None)
            if holder:
                covered[holder] += 1
            else:
                missing.append(r)
    os.makedirs(args.out, exist_ok=True)
    path, text = report.write_missing(missing, account, scope, args.out, owner)
    print(f"Google items in scope: {len(records)}  missing from Immich: {len(missing)}")
    for name, n in sorted(covered.items()):
        print(f"not listed because {name} holds a copy: {n}")
    print(text)
    print(f"plan: {path}  (download plan only: the userscript's \"Download from plan\" reads it; it cannot trash)")


def cmd_albums(args):
    prof, everyone = _setup(args)
    _refuse_profiled(args, [*args.albums, *args.inventory])
    db = _open(args.db)
    found, account = albums.load(args.albums)
    _check_account(account, prof, "the album export")
    if args.inventory:
        records, inv_account = _load_inventories(args.inventory, prof)
        if inv_account and account and inv_account != account:
            raise SystemExit("the inventory and the album export are from different Google accounts")
        albums.fill_from_inventory(found, records)
    if prof:
        config = _connection(prof)
        if not config[1]:
            raise immich.ImmichError(f"{prof.key_label} is not set")
        api = albums.Api(config)
    else:
        api = albums.Api()
    verified = _ensure_index(db, args, prof, _Family(prof, everyone, binds=[prof] if prof else []))
    if prof:
        profiles.bind_google(db, prof)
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
    prof, _ = _setup(args)
    db = _open(args.db)
    google = store.get_meta(db, "google_account")
    if prof:
        profiles.check_google(prof, google)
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
    if prof and google:
        header += f"Google account: {google}\n"
    print(report.write_outputs(decisions, args.out, header))


def cmd_profiles(args):
    if args.db is not None:
        raise ValueError("--db has no effect on `profiles check`: each profile has its own cache")
    everyone = profiles.load(args.profiles or profiles.FILE)
    chosen = everyone.values() if args.profile is None else [profiles.get(everyone, args.profile)]
    family = _Family(None, everyone, everyone.values())
    ok = True
    for p in chosen:
        lines, usable = profiles.check(p, everyone, family.seen, family.ask)
        print("\n".join(lines))
        ok = ok and usable
    return 0 if ok else 1


def build_parser():
    p = argparse.ArgumentParser(prog="gphotos-immich-prune",
                                description="Match a Google Photos inventory against Immich; write a dry-run report and trash plan.")
    p.add_argument("--db", help=f"sqlite cache (default {DEFAULT_DB}; not with --profile)")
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
    s.add_argument("--out", help="output directory (default: current, or out/NAME/ with --profile)")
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
    s.add_argument("--out", help="output directory (default: current, or out/NAME/ with --profile)")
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
    s.add_argument("--out", help="output directory (default: current, or out/NAME/ with --profile)")
    s.set_defaults(fn=cmd_albums)

    s = sub.add_parser("report", help="re-render summary/report/sample from the last match")
    s.add_argument("--year", type=int)
    s.add_argument("--out")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("profiles", help="check every profile's key, user, permissions and index")
    s.add_argument("action", choices=["check"])
    s.set_defaults(fn=cmd_profiles)

    for s in sub.choices.values():
        s.add_argument("--profile", metavar="NAME", help="use this person's accounts, cache and output folder")
        s.add_argument("--profiles", metavar="PATH", help=f"profiles file (default: {profiles.FILE})")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "date_to", None) and args.year is not None:
        parser.error("argument --to: not allowed with argument --year")
    try:
        code = args.fn(args)
    except sqlite3.Error as e:
        if "locked" in str(e):
            e = "it is locked by another run; wait for that to finish, then run again"
        print(f"error: cache database: {e}", file=sys.stderr)
        return 1
    except (immich.ImmichError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        while _opened:
            _opened.pop().close()
    return code or 0
