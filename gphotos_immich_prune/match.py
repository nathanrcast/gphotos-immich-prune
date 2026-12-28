"""Matching rules. The default for every item is KEEP; trash needs a proof."""
import functools
import json
import re
from bisect import bisect_left
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from . import store

TIME_TOL_MS = 2000
NEAR_MISS_MS = 86_400_000
DURATION_TOL_S = 1.0
# Keeps that mean "no good enough copy here". Policy keeps are not listed and never reach another account.
OTHER_ACCOUNT_REASONS = ("unmatched", "near_miss", "degraded", "duration_mismatch", "live_photo_no_video")


@dataclass
class Options:
    date_tolerance_ms: int = 0
    exact_checksum: bool = False
    only_quota: bool = False


@dataclass
class Decision:
    media_key: str
    dedup_key: str
    file_name: str
    year: int
    size: int
    takes_up_space: object
    decision: str
    reason: str
    tier: str = ""
    immich_id: str = ""
    note: str = ""
    owner: str = ""  # label of the other account holding the copy; empty for the person's own

    def as_dict(self):
        return asdict(self)


@dataclass
class Other:
    label: str
    db: object
    accepted: bool


def parse_tolerance(text):
    m = re.fullmatch(r"(\d+)\s*([smhd])", (text or "").strip().lower())
    if not m:
        raise ValueError(f"bad tolerance {text!r}; use e.g. 30s, 12h, 1d")
    return int(m.group(1)) * {"s": 1000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}[m.group(2)]


def local_ms(rec):
    ts = rec.get("timestamp")
    if ts is None:
        return None
    return ts + (rec.get("tzOffset") or 0)


def year_of(rec):
    lm = local_ms(rec)
    if lm is None:
        return 0
    return datetime.fromtimestamp(lm / 1000, tz=timezone.utc).year


def is_video(rec):
    return rec.get("duration") is not None and not rec.get("isLivePhoto")


def _dims_equal(rec, row):
    gw, gh, iw, ih = rec.get("width"), rec.get("height"), row["width"], row["height"]
    if not (gw and gh and iw and ih):
        return False
    return (gw, gh) == (iw, ih) or (gw, gh) == (ih, iw)


def _dt(rec, row):
    """Smallest time difference (ms): wall-clock compare, else UTC compare."""
    best = None
    lm = local_ms(rec)
    if lm is not None and row["local_ms"] is not None:
        best = abs(lm - row["local_ms"])
    ts = rec.get("timestamp")
    if ts is not None and row["utc_ms"] is not None:
        d = abs(ts - row["utc_ms"])
        best = d if best is None else min(best, d)
    return best


def _smaller_same_shape(rec, row):
    gw, gh, iw, ih = rec.get("width"), rec.get("height"), row["width"], row["height"]
    if not (gw and gh and iw and ih) or iw * ih >= gw * gh:
        return False
    a, b = sorted((gw / gh, gh / gw))[0], sorted((iw / ih, ih / iw))[0]
    return abs(a - b) <= 0.02


def _degraded(rec, row):
    gw, gh = rec.get("width"), rec.get("height")
    if gw and gh and row["width"] and row["height"] and row["width"] * row["height"] < gw * gh:
        return "immich resolution below google"
    if (not is_video(rec) and rec.get("isOriginalQuality") is not False
            and rec.get("size") and row["size"] is not None and row["size"] < rec["size"]):
        return "immich file smaller than google original"
    return ""


def _size_unknown(rec, row):
    """An original-quality photo can't be proved complete without both sizes. Not part of the candidate sort."""
    if is_video(rec) or rec.get("isOriginalQuality") is False or (rec.get("size") and row["size"] is not None):
        return ""
    return "file size unknown, so the immich copy can't be checked against google's original"


def _rows(db, sql, args):
    cur = db.execute(sql, args)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _candidates(db, rec):
    if not store.name_key(rec.get("fileName")):
        return []
    return _rows(
        db,
        "SELECT * FROM immich WHERE name_key=? AND trashed=0 AND offline=0",
        (store.name_key(rec.get("fileName")),),
    )


def _exact_candidates(db, rec):
    raw = store.decode_checksum(rec.get("dedupKey"))
    if not raw:
        return []
    return _rows(db, "SELECT * FROM immich WHERE checksum=? AND trashed=0 AND offline=0", (raw,))


def in_immich(db, rec):
    """Inclusive presence test for `missing`: 'checksum', 'name_time' or '' (not in Immich)."""
    if _exact_candidates(db, rec):
        return "checksum"
    for row in _candidates(db, rec):
        d = _dt(rec, row)
        if d is not None and d <= NEAR_MISS_MS:
            return "name_time"
    return ""


def holds_copy(db, rec):
    """Stricter than `in_immich`, for another person's library: the same bytes, or a copy good enough to trash on."""
    return bool(_exact_candidates(db, rec)) or decide_one(db, rec, Options()).decision == "trash"


def _base(rec, decision, reason, tier="", immich_id="", note=""):
    return Decision(
        media_key=rec.get("mediaKey", ""), dedup_key=rec.get("dedupKey", ""),
        file_name=rec.get("fileName") or "", year=year_of(rec), size=rec.get("size") or 0,
        takes_up_space=rec.get("takesUpSpace"), decision=decision, reason=reason,
        tier=tier, immich_id=immich_id, note=note,
    )


def _evaluate(rec, row, tier):
    """Apply the keep checks to one chosen Immich match; return a Decision."""
    if rec.get("isLivePhoto") and not row["live_video_id"]:
        return _base(rec, "keep", "live_photo_no_video", tier, row["id"],
                     "immich copy has no livePhotoVideoId; trashing would drop the video half")
    if tier != "exact":
        if is_video(rec):
            gd = rec["duration"] / 1000.0
            if row["duration_s"] is None or abs(gd - row["duration_s"]) > DURATION_TOL_S:
                return _base(rec, "keep", "duration_mismatch", tier, row["id"],
                             f"google {gd:.1f}s vs immich {row['duration_s']}")
        if row["type"] in ("VIDEO", None) and rec.get("duration") is None and not rec.get("isLivePhoto"):
            return _base(rec, "keep", "duration_mismatch", tier, row["id"],
                         "immich copy is a video or of unknown type, but google has no duration for this item")
        why = _degraded(rec, row) or _size_unknown(rec, row)
        if why:
            return _base(rec, "keep", "degraded", tier, row["id"], why)
    return _base(rec, "trash", "matched", tier, row["id"])


def _policy_keep(rec):
    if rec.get("inSharedAlbum") is True:
        return "shared_album"
    if rec.get("isOwned") is not True:
        return "not_owned" if rec.get("isOwned") is False else "unknown_owner"
    if rec.get("inSharedAlbum") is not False:
        return "unknown_album_info"
    if rec.get("timestamp") is None:
        return "no_timestamp"
    return ""


def decide_one(db, rec, opts):
    reason = _policy_keep(rec)
    return _base(rec, "keep", reason) if reason else _match(db, rec, opts)[0]


def _match(db, rec, opts):
    """What the index alone says, and the ids of the assets it matched."""
    if opts.exact_checksum:
        ex = _exact_candidates(db, rec)
        if ex:
            ex.sort(key=lambda r: (not r["live_video_id"], r["id"]))
            return _evaluate(rec, ex[0], "exact"), {ex[0]["id"]}

    meta, tol, near, smaller = [], [], [], []
    other_shape = set()  # other dimensions, but inside the time window
    for row in _candidates(db, rec):
        d = _dt(rec, row)
        if d is None:
            continue
        if not _dims_equal(rec, row):
            if d <= TIME_TOL_MS:
                other_shape.add(row["id"])
                if _smaller_same_shape(rec, row):
                    smaller.append(row)
            continue
        if d <= TIME_TOL_MS:
            meta.append((d, row))
        elif opts.date_tolerance_ms and d <= opts.date_tolerance_ms:
            tol.append((d, row))
        elif d <= max(NEAR_MISS_MS, opts.date_tolerance_ms):
            near.append((d, row))

    for group, tier in ((meta, "metadata"), (tol, "metadata_tolerance")):
        if group:
            group.sort(key=lambda x: (bool(_degraded(rec, x[1])), not x[1]["live_video_id"], x[0], x[1]["id"]))
            if tier == "metadata_tolerance" and len(group) > 1:
                return (_base(rec, "keep", "near_miss", tier, group[0][1]["id"],
                              f"{len(group)} immich assets fit the date tolerance"), set())
            dec = _evaluate(rec, group[0][1], tier)
            if tier == "metadata_tolerance" and dec.decision == "trash":
                dec.note = f"date differs by {group[0][0] / 1000:.0f}s (opt-in tolerance)"
            # The sort can prefer a neighbour, so the nearest asset is claimed too: it may be the record's own.
            nearest = min(d for d, _ in group)
            claims = {dec.immich_id, *(row["id"] for d, row in group if d == nearest)}
            if tier == "metadata_tolerance":
                claims |= other_shape
            return dec, claims
    if smaller:
        return (_base(rec, "keep", "degraded", "metadata", smaller[0]["id"],
                      "same name and time, but immich copy has lower resolution"), set())
    if near:
        near.sort(key=lambda x: x[0])
        return (_base(rec, "keep", "near_miss", "", near[0][1]["id"],
                      f"same name and dimensions, date differs by {near[0][0] / 1000:.0f}s"), set())
    return _base(rec, "keep", "unmatched"), set()


def _timeline(db):
    """(local, utc) lists of (ms, id), sorted; no SQL index covers the times."""
    rows = db.execute("SELECT id, local_ms, utc_ms FROM immich WHERE trashed=0 AND offline=0").fetchall()
    return [sorted((row[i], row[0]) for row in rows if row[i] is not None) for i in (1, 2)]


def _claims(db, rec, opts, timeline):
    """Ids of the assets this record may be the source of: those it matched, else all that its
    name and time leave possible. A missing name or time matches anything; dimensions don't count."""
    ids = _match(db, rec, opts)[1]
    if ids:
        return ids
    window = max(TIME_TOL_MS, opts.date_tolerance_ms)
    if store.name_key(rec.get("fileName")):
        untimed = rec.get("timestamp") is None
        for row in _candidates(db, rec):
            d = _dt(rec, row)
            if untimed or (d is not None and d <= window):
                ids.add(row["id"])
    elif rec.get("timestamp") is not None:  # neither name nor time: nothing to go on
        for column, ms in zip(timeline(), (local_ms(rec), rec["timestamp"])):
            found = column[bisect_left(column, (ms - window,)):bisect_left(column, (ms + window + 1,))]
            ids.update(asset_id for _, asset_id in found)
    return ids


def _doubtful(rec, d):
    """An ambiguous tolerance, or a video for a record without a duration: another account can't settle it."""
    return ((d.reason == "near_miss" and d.tier == "metadata_tolerance")
            or (d.reason == "duration_mismatch" and rec.get("duration") is None))


def _across(db, rec, opts, others):
    own = decide_one(db, rec, opts)
    if own.reason not in OTHER_ACCOUNT_REASONS:
        return own
    exact_only = _doubtful(rec, own)
    for accepted in (True, False):
        for o in others:
            if o.accepted is not accepted:
                continue
            d = decide_one(o.db, rec, opts)
            if d.decision != "trash" or (exact_only and d.tier != "exact"):
                continue
            d.owner = o.label
            if not accepted:
                d.decision, d.reason = "keep", "other_account"
                d.note = f"{o.label}'s account holds a good copy; it counts only if accept_from names {o.label}"
            return d
    return own


def decide(db, records, opts=None, others=(), unscoped=()):
    """Decide each record against the person's own index, then `others` in the order given (accepted first).
    `unscoped` records get no decision, but their claims count."""
    opts = opts or Options()
    out = [_across(db, r, opts, others) for r in records]

    # Two labels can stand for one Immich user, so copies are grouped by user, not by label.
    who = {o.label: store.get_meta(o.db, "immich_user_id") or o.label for o in others}
    who[""] = store.get_meta(db, "immich_user_id") or ""
    # Every record claims, kept or not: a sibling must not be trashed on the copy of a kept one.
    everyone = [*records, *unscoped]
    claimed, claimants = [set() for _ in everyone], {}
    for label, index in [("", db), *((o.label, o.db) for o in others if o.accepted)]:
        timeline = functools.cache(functools.partial(_timeline, index))
        for i, r in enumerate(everyone):
            for asset_id in _claims(index, r, opts, timeline):
                claimed[i].add((who[label], asset_id))
                claimants.setdefault((who[label], asset_id), set()).add(i)
    # Any contested claim keeps, so losing one account's copy can't move a sibling onto another's.
    for d, mine in zip(out, claimed):
        if d.decision == "trash":
            n, asset_id = max((len(claimants[c]), c[1]) for c in mine)
            if n > 1:
                d.decision, d.reason = "keep", "many_to_one"
                d.note = f"{n} google items map to immich asset {asset_id}"

    if opts.only_quota:
        for d in out:
            if d.decision == "trash" and d.takes_up_space is not True:
                d.decision = "keep"
                d.reason = "only_quota_free" if d.takes_up_space is False else "only_quota_unknown"
    return out


def decisions_to_json(ds):
    return json.dumps([d.as_dict() for d in ds])
