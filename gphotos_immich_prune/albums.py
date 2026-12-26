"""Copy Google album membership to Immich. Additive only: create albums and add assets, never remove, rename or share."""
import csv
import json
import os
from collections import Counter
from dataclasses import dataclass, field

from . import immich, match, store

ADD_BATCH = 500
FILL_KEYS = ("fileName", "size", "width", "height", "duration", "tzOffset", "isLivePhoto", "timestamp")


@dataclass
class AlbumPlan:
    key: str
    title: str
    complete: bool
    items: list = field(default_factory=list)  # (record, status, immich_id)
    immich_id: str = ""
    action: str = ""  # create | add | skip
    note: str = ""

    @property
    def asset_ids(self):
        return list(dict.fromkeys(i for _, _, i in self.items if i))

    @property
    def missing(self):
        return [r for r, status, _ in self.items if status == "missing"]


def load(paths):
    """Read google-albums.json files; return (non-shared albums, account)."""
    albums, accounts = {}, set()
    for p in paths:
        with open(p) as fh:
            data = json.load(fh)
        if data.get("kind") != "albums" or not isinstance(data.get("albums"), list):
            raise ValueError(f"{p} is not an album export (google-albums.json)")
        accounts.add(data.get("account"))
        for a in data["albums"]:
            if a.get("isShared") is False:
                albums[a["mediaKey"]] = a
    if len(accounts) > 1:
        raise ValueError("album exports are from different Google accounts; run them separately")
    return list(albums.values()), (accounts.pop() if accounts else None)


def fill_from_inventory(albums, records):
    """Fill fields the album export lacks, joined by dedupKey (album and library mediaKeys can differ)."""
    by_dedup = {r["dedupKey"]: r for r in records if r.get("dedupKey")}
    for a in albums:
        for it in a["items"]:
            src = by_dedup.get(it.get("dedupKey"))
            if src:
                it["mediaKey"] = src["mediaKey"]
                for k in FILL_KEYS:
                    if it.get(k) is None:
                        it[k] = src.get(k)


def match_item(db, rec):
    """Return (status, immich_id): checksum, metadata, near_date, ambiguous or missing."""
    exact = match._exact_candidates(db, rec)
    if exact:
        exact.sort(key=lambda r: (not r["live_video_id"], r["id"]))
        return "checksum", exact[0]["id"]
    timed, near = [], []
    for row in match._candidates(db, rec):
        d = match._dt(rec, row)
        if d is None:
            continue
        if d <= match.TIME_TOL_MS:
            timed.append((not match._dims_equal(rec, row), d, -(row["size"] or 0), row["id"]))
        elif d <= match.NEAR_MISS_MS:
            near.append(row)
    if timed:
        return "metadata", min(timed)[-1]
    if not near:
        return "missing", ""
    same = [r for r in near if match._dims_equal(rec, r) and _duration_ok(rec, r)]
    return ("near_date", same[0]["id"]) if len(same) == 1 else ("ambiguous", "")


def _duration_ok(rec, row):
    if not match.is_video(rec):
        return True
    return row["duration_s"] is not None and abs(rec["duration"] / 1000 - row["duration_s"]) <= match.DURATION_TOL_S


def title_key(title):
    return (title or "").strip().casefold()


def _is_shared(album):
    return len(album.get("albumUsers") or []) > 1 or bool(album.get("hasSharedLink")) or bool(album.get("shared"))


def build(db, albums, existing, only=(), exclude=()):
    """Match every item and pick a target Immich album. `existing` = Immich albums owned by the key's user."""
    dup_titles = Counter(title_key(a.get("title")) for a in albums)
    known = {title_key(a.get("title")) for a in albums}
    for t in (*only, *exclude):
        if title_key(t) not in known:
            raise ValueError(f"no non-shared Google album is titled {t!r}")
    only, exclude = {title_key(t) for t in only}, {title_key(t) for t in exclude}
    by_id = {a["id"]: a for a in existing}
    mapped = dict(db.execute("SELECT google_key, immich_id FROM album_map"))
    claimed = set(mapped.values())
    plans = []
    for a in sorted(albums, key=lambda a: (title_key(a.get("title")), a["mediaKey"])):
        tk = title_key(a.get("title"))
        if (only and tk not in only) or tk in exclude:
            continue
        p = AlbumPlan(a["mediaKey"], (a.get("title") or "").strip(), a.get("complete") is True)
        p.items = [(r, *match_item(db, r)) for r in a["items"]]
        plans.append(p)
        named = [e for e in existing if title_key(e.get("albumName")) == tk and e["id"] not in claimed]
        if not tk:
            p.action, p.note = "skip", "no title in Google"
        elif not p.asset_ids:
            p.action, p.note = "skip", "none of its items are in Immich yet"
        elif mapped.get(p.key) in by_id:
            if _is_shared(by_id[mapped[p.key]]):
                p.action, p.note = "skip", "its Immich album has been shared since the first copy; adding would expose private photos"
            else:
                p.action, p.immich_id = "add", mapped[p.key]
        elif not named:
            p.action = "create"
        elif len(named) > 1 or dup_titles[tk] > 1:
            p.action, p.note = "skip", "several albums share this title; rename one, then re-run"
        elif _is_shared(named[0]):
            p.action, p.note = "skip", "the Immich album with this title is shared; adding would expose private photos"
        else:
            p.action, p.immich_id, p.note = "add", named[0]["id"], "existing Immich album with the same title"
        if not p.complete:
            p.note = "; ".join(filter(None, [p.note, "Google export of this album is incomplete"]))
    return plans


def apply(db, plans, api, log=print):
    """Create albums and add assets. Safe to re-run: the mapping is saved before any asset is added."""
    failed = 0
    for p in plans:
        if p.action == "skip":
            continue
        if p.action == "create":
            p.immich_id = api.create_album(p.title)
        db.execute("INSERT OR REPLACE INTO album_map VALUES (?,?)", (p.key, p.immich_id))
        db.commit()
        added = present = 0
        errors = Counter()
        ids = p.asset_ids
        for i in range(0, len(ids), ADD_BATCH):
            for r in api.add_assets(p.immich_id, ids[i:i + ADD_BATCH]):
                if r.get("success"):
                    added += 1
                elif r.get("error") == "duplicate":
                    present += 1
                else:
                    errors[r.get("error") or "unknown"] += 1
        failed += sum(errors.values())
        tail = "".join(f", {n} failed ({e})" for e, n in errors.items())
        log(f"  {p.title}: {added} added, {present} already there{tail}")
    return failed


def write_report(plans, outdir):
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "albums.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["title", "action", "items", "in_immich", "ambiguous", "missing", "immich_album_id", "note"])
        for p in plans:
            c = Counter(s for _, s, _ in p.items)
            w.writerow([p.title, p.action, len(p.items), sum(1 for x in p.items if x[2]),
                        c["ambiguous"], c["missing"], p.immich_id, p.note])
    with open(os.path.join(outdir, "album-items.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["album", "file_name", "status", "immich_id", "media_key"])
        for p in plans:
            for r, status, iid in p.items:
                w.writerow([p.title, r.get("fileName") or "", status, iid, r.get("mediaKey")])
    lines = [f"{'action':<7} {'items':>6} {'found':>6} {'unsure':>6} {'missing':>7}  title"]
    for p in plans:
        c = Counter(s for _, s, _ in p.items)
        found = sum(1 for x in p.items if x[2])
        note = f"  ({p.note})" if p.note else ""
        lines.append(f"{p.action:<7} {len(p.items):>6} {found:>6} {c['ambiguous']:>6} {c['missing']:>7}  {p.title or '(untitled)'}{note}")
    return "\n".join(lines)


def missing_records(plans):
    """Album items Immich lacks, once each."""
    return list({r.get("dedupKey") or r["mediaKey"]: r for p in plans for r in p.missing}.values())


class Api:
    def __init__(self, config=None):
        self.url, self.key = config or immich._config()

    def owned_albums(self):
        return immich._request("GET", f"{self.url}/api/albums?isOwned=true", self.key, perm="album.read")

    def create_album(self, title):
        # Never retried: a retry after a lost response would create a second album.
        return immich._request("POST", f"{self.url}/api/albums", self.key, {"albumName": title},
                               retries=1, perm="album.create")["id"]

    def add_assets(self, album_id, ids):
        return immich._request("PUT", f"{self.url}/api/albums/{album_id}/assets", self.key, {"ids": ids},
                               perm="albumAsset.create")
