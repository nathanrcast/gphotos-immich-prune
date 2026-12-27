import base64
import contextlib
import hashlib
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gphotos_immich_prune import immich, match, store  # noqa: E402

T = 1_600_000_000_000  # ms, 2020-09-13T12:26:40Z
ISO = "2020-09-13T12:26:40.000Z"


def rec(**kw):
    r = dict(mediaKey="m1", dedupKey="d1", timestamp=T, tzOffset=0, width=4000, height=3000,
             duration=None, fileName="IMG_0001.JPG", size=3_000_000, takesUpSpace=True,
             isOwned=True, isLivePhoto=False, isOriginalQuality=True, inSharedAlbum=False)
    r.update(kw)
    return r


def asset(**kw):
    a = {"id": "a1", "originalFileName": "IMG_0001.JPG", "checksum": "AAAAAAAAAAAAAAAAAAAAAAAAAAA=",
         "localDateTime": ISO, "fileCreatedAt": ISO, "isTrashed": False, "isOffline": False,
         "livePhotoVideoId": None, "type": "IMAGE", "duration": "0:00:00.00000",
         "exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000, "fileSizeInByte": 3_000_000}}
    exif = kw.pop("exif", None)
    a.update(kw)
    if exif:
        a["exifInfo"] = {**a["exifInfo"], **exif}
    return a


def run(records, assets, **opts):
    with contextlib.closing(store.connect()) as db:
        for a in assets:
            store.add_asset(db, a)
        return match.decide(db, records, match.Options(**opts))


def one(r, assets, **opts):
    return run([r], assets, **opts)[0]


class KeepRules(unittest.TestCase):
    def test_shared_album_keep(self):
        d = one(rec(inSharedAlbum=True), [asset()])
        self.assertEqual((d.decision, d.reason), ("keep", "shared_album"))

    def test_not_owned_keep(self):
        d = one(rec(isOwned=False), [asset()])
        self.assertEqual((d.decision, d.reason), ("keep", "not_owned"))

    def test_unknown_album_info_keep(self):
        d = one(rec(inSharedAlbum=None), [asset()])
        self.assertEqual((d.decision, d.reason), ("keep", "unknown_album_info"))


class OtherAccounts(unittest.TestCase):
    def index(self, user, *assets):
        db = store.connect()
        self.addCleanup(db.close)
        for a in assets:
            store.add_asset(db, a)
        if user:
            store.set_meta(db, "immich_user_id", user)
        return db

    def decide(self, records, own=(), others=(), **opts):
        others = [match.Other(label, self.index(f"{label}-id", *assets), accepted)
                  for label, accepted, assets in others]
        return match.decide(self.index("own-id", *own), records, match.Options(**opts), others)

    def only(self, *a, **kw):
        d = self.decide([kw.pop("r", rec())], *a, **kw)[0]
        return d.decision, d.reason, d.owner

    def test_accepted_copy_is_trash_and_unaccepted_is_not(self):
        self.assertEqual(self.only(others=[("bob", True, [asset()])]), ("trash", "matched", "bob"))
        self.assertEqual(self.only(others=[("bob", False, [asset()])]), ("keep", "other_account", "bob"))
        self.assertEqual(self.only(others=[("bob", False, [])]), ("keep", "unmatched", ""))

    def test_accepted_accounts_first_in_order_then_the_rest(self):
        copies = [("carol", False, [asset()]), ("bob", True, [asset()]), ("dave", True, [asset()])]
        self.assertEqual(self.only(others=copies), ("trash", "matched", "bob"))

    def test_own_copy_wins(self):
        self.assertEqual(self.only([asset()], [("bob", True, [asset()])]), ("trash", "matched", ""))

    def test_only_a_trash_counts_from_another_account(self):
        small = asset(exif={"fileSizeInByte": 10})
        own = [asset(livePhotoVideoId=None, exif={"fileSizeInByte": 10})]
        self.assertEqual(self.only(own, [("bob", True, [small])]), ("keep", "degraded", ""))
        self.assertEqual(self.only(own, [("bob", False, [small])]), ("keep", "degraded", ""))

    def test_every_missing_copy_reason_reaches_an_accepted_account(self):
        later = "2020-09-13T15:00:00.000Z"
        video = rec(duration=10_000)
        live = rec(isLivePhoto=True)
        for r, own, good in (
            (rec(), [], asset()),
            (rec(), [asset(localDateTime=later, fileCreatedAt=later)], asset()),
            (rec(), [asset(exif={"fileSizeInByte": 10})], asset()),
            (video, [asset(duration="0:00:30.00000")], asset(duration="0:00:10.00000")),
            (live, [asset()], asset(livePhotoVideoId="v")),
        ):
            self.assertEqual(self.only(own, [("bob", True, [good])], r=r), ("trash", "matched", "bob"))
        self.assertEqual({"unmatched", "near_miss", "degraded", "duration_mismatch", "live_photo_no_video"},
                         set(match.OTHER_ACCOUNT_REASONS))

    def test_policy_keeps_never_reach_another_account(self):
        for kw in ({"inSharedAlbum": True}, {"inSharedAlbum": None}, {"isOwned": False}, {"isOwned": None},
                   {"timestamp": None}):
            looked = []
            real = match.decide_one

            def spy(db, r, opts):
                looked.append(db)
                return real(db, r, opts)

            with mock.patch.object(match, "decide_one", spy):
                got = self.only(others=[("bob", True, [asset()]), ("carol", False, [asset()])], r=rec(**kw))
            self.assertEqual((got[0], got[2], len(looked)), ("keep", "", 1))

    def test_many_to_one_is_grouped_by_owner_and_id(self):
        two = [rec(), rec(mediaKey="m2", dedupKey="d2", fileName="IMG_0002.JPG")]
        second = asset(originalFileName="IMG_0002.JPG")
        ds = self.decide(two, [asset()], [("bob", True, [second])])
        self.assertEqual([(d.decision, d.owner) for d in ds], [("trash", ""), ("trash", "bob")])
        ds = self.decide([rec(), rec(mediaKey="m2")], others=[("bob", True, [asset()])])
        self.assertEqual([d.reason for d in ds], ["many_to_one"] * 2)

    def test_two_labels_for_one_user_are_one_owner(self):
        own = self.index("own-id", asset())
        same = self.index("own-id", asset(originalFileName="IMG_0002.JPG"))
        two = [rec(), rec(mediaKey="m2", fileName="IMG_0002.JPG")]
        ds = match.decide(own, two, others=[match.Other("alice2", same, True)])
        self.assertEqual([d.reason for d in ds], ["many_to_one"] * 2)

    def test_only_quota_runs_last(self):
        got = self.only(others=[("bob", True, [asset()])], r=rec(takesUpSpace=False), only_quota=True)
        self.assertEqual(got, ("keep", "only_quota_free", "bob"))


class Matching(unittest.TestCase):
    def test_metadata_match_trash(self):
        d = one(rec(), [asset()])
        self.assertEqual((d.decision, d.tier, d.immich_id), ("trash", "metadata", "a1"))

    def test_filename_case_and_copy_suffix(self):
        d = one(rec(fileName="img_0001 (1).jpg"), [asset()])
        self.assertEqual(d.decision, "trash")

    def test_repeated_name_across_years_not_cross_matched(self):
        later = "2021-09-13T12:26:40.000Z"
        a_old = asset(id="old")
        a_new = asset(id="new", localDateTime=later, fileCreatedAt=later)
        r_old = rec(mediaKey="g_old")
        r_new = rec(mediaKey="g_new", timestamp=T + 365 * 86_400_000)
        r_orphan = rec(mediaKey="g_orphan", timestamp=T + 3 * 365 * 86_400_000)
        out = {d.media_key: d for d in run([r_old, r_new, r_orphan], [a_old, a_new])}
        self.assertEqual(out["g_old"].immich_id, "old")
        self.assertEqual(out["g_new"].immich_id, "new")
        self.assertEqual((out["g_orphan"].decision, out["g_orphan"].reason), ("keep", "unmatched"))

    def test_rotated_dims_match(self):
        d = one(rec(width=3000, height=4000), [asset()])
        self.assertEqual(d.decision, "trash")

    def test_wall_clock_with_timezone(self):
        # Google UTC ts + tz offset equals Immich local wall clock.
        d = one(rec(timestamp=T - 5 * 3_600_000, tzOffset=-5 * 3_600_000 * -1), [asset()])
        self.assertEqual(d.decision, "trash")

    def test_trashed_immich_asset_ignored(self):
        d = one(rec(), [asset(isTrashed=True)])
        self.assertEqual(d.reason, "unmatched")

    def test_degraded_immich_copy_keep(self):
        d = one(rec(), [asset(exif={"exifImageWidth": 2000, "exifImageHeight": 1500})])
        self.assertEqual((d.decision, d.reason), ("keep", "degraded"))
        d = one(rec(), [asset(exif={"fileSizeInByte": 1_000_000})])
        self.assertEqual((d.decision, d.reason), ("keep", "degraded"))

    def test_live_photo_without_video_keep(self):
        r = rec(isLivePhoto=True)
        d = one(r, [asset()])
        self.assertEqual((d.decision, d.reason), ("keep", "live_photo_no_video"))
        d = one(r, [asset(livePhotoVideoId="v1")])
        self.assertEqual(d.decision, "trash")

    def test_video_duration_mismatch_keep(self):
        r = rec(fileName="MOV_1.MP4", duration=10_000, size=50_000_000)
        base = dict(originalFileName="MOV_1.MP4", type="VIDEO")
        d = one(r, [asset(duration="0:00:10.400", **base)])
        self.assertEqual(d.decision, "trash")
        d = one(r, [asset(duration="0:00:14.000", **base)])
        self.assertEqual((d.decision, d.reason), ("keep", "duration_mismatch"))

    def test_many_to_one_keep(self):
        r1 = rec(mediaKey="g1")
        r2 = rec(mediaKey="g2", fileName="IMG_0001 (1).JPG")
        out = run([r1, r2], [asset()])
        self.assertEqual([(d.decision, d.reason) for d in out], [("keep", "many_to_one")] * 2)

    def test_exact_checksum_only_with_flag(self):
        digest = hashlib.sha1(b"x").digest()
        key = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        a = asset(originalFileName="other.jpg", checksum=base64.b64encode(digest).decode())
        r = rec(dedupKey=key)
        self.assertEqual(one(r, [a]).reason, "unmatched")
        d = one(r, [a], exact_checksum=True)
        self.assertEqual((d.decision, d.tier), ("trash", "exact"))


class FailClosed(unittest.TestCase):
    """GX-24: each guard only turns a trash into a keep."""
    FIRST = dict(mediaKey="g1", dedupKey="x1", fileName="IMG_0001 (1).JPG", timestamp=T - 1000)
    SECOND = dict(mediaKey="g2", dedupKey="x2", fileName="IMG_0001 (2).JPG")

    def pair(self, first, assets, second=None, **opts):
        ds = run([rec(**{**self.FIRST, **first}), rec(**{**self.SECOND, **(second or {})})], assets, **opts)
        return [(d.decision, d.reason) for d in ds]

    def test_policy_kept_record_claims_its_asset(self):
        for kw, reason in (({"inSharedAlbum": True}, "shared_album"), ({"isOwned": False}, "not_owned"),
                           ({"isOwned": None}, "unknown_owner"), ({"inSharedAlbum": None}, "unknown_album_info")):
            self.assertEqual(self.pair(kw, [asset()]), [("keep", reason), ("keep", "many_to_one")])

    def test_degraded_record_claims_its_asset(self):
        self.assertEqual(self.pair({"size": 9_000_000}, [asset()]),
                         [("keep", "degraded"), ("keep", "many_to_one")])

    def test_record_with_only_a_smaller_copy_claims_it(self):
        self.assertEqual(self.pair({"width": 8000, "height": 6000}, [asset()]),
                         [("keep", "degraded"), ("keep", "many_to_one")])

    def test_ambiguous_tolerance_record_claims_every_fit(self):
        later = "2020-09-13T20:26:40.000Z"
        assets = [asset(), asset(id="a2", localDateTime=later, fileCreatedAt=later)]
        first = {"timestamp": T + 3 * 3_600_000}
        self.assertEqual(self.pair(first, assets, date_tolerance_ms=86_400_000),
                         [("keep", "near_miss"), ("keep", "many_to_one")])

    def test_policy_kept_record_claims_in_an_accepted_account(self):
        own, bob = store.connect(), store.connect()
        self.addCleanup(own.close)
        self.addCleanup(bob.close)
        store.add_asset(bob, asset())
        records = [rec(**self.FIRST, inSharedAlbum=True), rec(**self.SECOND)]
        ds = match.decide(own, records, others=[match.Other("bob", bob, True)])
        self.assertEqual([(d.reason, d.owner) for d in ds], [("shared_album", ""), ("many_to_one", "bob")])

    def test_contested_own_claim_keeps_a_copy_borrowed_from_another_account(self):
        own, bob = store.connect(), store.connect()
        self.addCleanup(own.close)
        self.addCleanup(bob.close)
        store.add_asset(own, asset(exif={"fileSizeInByte": 100}))
        early = "2020-09-13T12:26:38.000Z"
        store.add_asset(bob, asset(id="b1", localDateTime=early, fileCreatedAt=early))
        records = [rec(**self.FIRST), rec(**{**self.SECOND, "timestamp": T + 1000})]
        ds = match.decide(own, records, others=[match.Other("bob", bob, True)])
        self.assertEqual([(d.reason, d.owner) for d in ds], [("many_to_one", "bob"), ("degraded", "")])

    def test_missing_or_differing_field_is_a_wildcard_for_claims(self):
        kept = {"inSharedAlbum": True}
        for kw in ({"fileName": None}, {"fileName": ""}, {"timestamp": None}, {"width": None}, {"height": None},
                   {"width": 3000, "height": 2250}, {"width": 1920, "height": 1080}):
            self.assertEqual(self.pair({**kept, **kw}, [asset()])[1], ("keep", "many_to_one"), kw)

    def test_wildcard_claims_are_bounded(self):
        hour = 3_600_000
        for kw in ({"fileName": None, "timestamp": None}, {"fileName": None, "timestamp": T + hour},
                   {"width": None, "timestamp": T + hour}, {"timestamp": None, "fileName": "OTHER.JPG"}):
            self.assertEqual(self.pair({"inSharedAlbum": True, **kw}, [asset()])[1], ("trash", "matched"), kw)

    def test_wildcard_window_follows_the_tolerance(self):
        for kw in ({"fileName": None}, {"width": None}):
            first = {"inSharedAlbum": True, "timestamp": T + 3 * 3_600_000, **kw}
            self.assertEqual(self.pair(first, [asset()], date_tolerance_ms=86_400_000)[1],
                             ("keep", "many_to_one"), kw)

    def test_nameless_record_claims_by_wall_clock_or_utc(self):
        for a in (asset(fileCreatedAt="2020-09-13T02:00:00.000Z"), asset(localDateTime="2020-09-13T02:00:00.000Z")):
            self.assertEqual(self.pair({"fileName": None, "inSharedAlbum": True}, [a],
                                       second={"timestamp": T})[1], ("keep", "many_to_one"))

    def test_several_smaller_copies_are_all_claimed(self):
        def at(asset_id, sec):
            iso = f"2020-09-13T12:26:{sec}Z"
            return asset(id=asset_id, localDateTime=iso, fileCreatedAt=iso)

        ds = self.pair({"timestamp": T, "width": 8000, "height": 6000}, [at("a1", "38.500"), at("a2", "41.500")],
                       second={"timestamp": T + 1500})
        self.assertEqual(ds, [("keep", "degraded"), ("keep", "many_to_one")])

    def test_ambiguous_tolerance_claim_is_not_only_the_nearest(self):
        later = "2020-09-13T20:26:40.000Z"
        assets = [asset(), asset(id="a2", localDateTime=later, fileCreatedAt=later)]
        ds = self.pair({"timestamp": T + 3 * 3_600_000}, assets, second={"timestamp": T + 8 * 3_600_000},
                       date_tolerance_ms=86_400_000)
        self.assertEqual(ds, [("keep", "near_miss"), ("keep", "many_to_one")])

    def test_policy_kept_record_claims_in_the_exact_tier(self):
        digest = "AAAAAAAAAAAAAAAAAAAAAAAAAAA="
        ds = self.pair({"dedupKey": digest, "fileName": "OTHER.JPG", "inSharedAlbum": True}, [asset()],
                       exact_checksum=True)
        self.assertEqual(ds, [("keep", "shared_album"), ("keep", "many_to_one")])

    def test_unaccepted_account_claims_nothing(self):
        own, bob = store.connect(), store.connect()
        self.addCleanup(own.close)
        self.addCleanup(bob.close)
        for i, sec in (("a1", "38.500"), ("a2", "41.500")):
            iso = f"2020-09-13T12:26:{sec}Z"
            store.add_asset(own, asset(id=i, localDateTime=iso, fileCreatedAt=iso))
        store.add_asset(bob, asset())
        records = [rec(**{**self.FIRST, "timestamp": T - 1500}), rec(**{**self.SECOND, "timestamp": T + 1500})]
        ds = match.decide(own, records, others=[match.Other("bob", bob, False)])
        self.assertEqual([d.decision for d in ds], ["trash", "trash"])

    def test_asset_of_unknown_type_without_google_duration_keep(self):
        d = one(rec(), [asset(type=None)])
        self.assertEqual((d.decision, d.reason), ("keep", "duration_mismatch"))

    def test_video_size_is_not_required(self):
        video = asset(type="VIDEO", duration="0:00:10.00000", exif={"fileSizeInByte": None})
        self.assertEqual(one(rec(duration=10_000, size=None), [video]).decision, "trash")

    def stamp(self, asset_id, ms, **kw):
        iso = datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds")
        return asset(id=asset_id, localDateTime=iso, fileCreatedAt=iso, **kw)

    def test_nearest_asset_is_claimed_when_the_sort_prefers_another(self):
        preferred = (dict(livePhotoVideoId="v"), {}), ({}, dict(exif={"fileSizeInByte": 100}))
        for better, worse in preferred:
            assets = [self.stamp("a1", T, **worse), self.stamp("a2", T + 1500, **better)]
            ds = self.pair({"timestamp": T, "inSharedAlbum": True}, assets,
                           second={"timestamp": T - 1000, "size": 50})
            self.assertEqual(ds[1], ("keep", "many_to_one"), better or worse)

    def test_every_equally_near_asset_is_claimed(self):
        small = {"exif": {"fileSizeInByte": 100}}
        assets = [self.stamp("a1", T, **small), self.stamp("a2", T, **small),
                  self.stamp("a3", T + 1500)]
        ds = run([rec(mediaKey="g1", timestamp=T, inSharedAlbum=True),
                  rec(mediaKey="g2", timestamp=T - 1000, size=50)], [assets[1], assets[0], assets[2]])
        self.assertEqual(ds[1].reason, "many_to_one")
        claims = match._match(self.index(assets), rec(), match.Options())[1]
        self.assertEqual(claims, {"a1", "a2", "a3"})

    def test_tolerance_match_also_claims_the_close_asset_of_other_dims(self):
        other = {"exif": {"exifImageWidth": 3000, "exifImageHeight": 2250}}
        first = {"width": 3000, "height": 2250, "inSharedAlbum": True, "timestamp": T}
        ds = self.pair(first, [asset(), self.stamp("a9", T + 5 * 3_600_000, **other)],
                       second={"timestamp": T + 1000}, date_tolerance_ms=86_400_000)
        self.assertEqual(ds[1], ("keep", "many_to_one"))

    def test_nameless_window_includes_its_last_millisecond(self):
        for offset, expected in ((-2001, "trash"), (-2000, "keep"), (2000, "keep"), (2001, "trash")):
            first = {"fileName": None, "inSharedAlbum": True, "timestamp": T + offset}
            self.assertEqual(self.pair(first, [asset()])[1][0], expected, offset)

    def index(self, assets):
        db = store.connect()
        self.addCleanup(db.close)
        for a in assets:
            store.add_asset(db, a)
        return db

    def test_doubtful_own_match_borrows_only_on_an_exact_checksum(self):
        hour = 3_600_000
        digest = "AAAAAAAAAAAAAAAAAAAAAAAAAAA="
        ambiguous = [self.stamp("a1", T - 4 * hour), self.stamp("a2", T + 8 * hour)]
        video = [asset(type="VIDEO", duration="0:00:03.00000", checksum=None)]
        for own, theirs, reason in ((ambiguous, self.stamp("b1", T - 4 * hour), "near_miss"),
                                    (video, asset(id="b1"), "duration_mismatch")):
            own = [{**a, "checksum": None} for a in own]
            for accepted in (True, False):
                opts = match.Options(date_tolerance_ms=24 * hour, exact_checksum=True)
                others = [match.Other("bob", self.index([theirs]), accepted)]
                d = match.decide(self.index(own), [rec(dedupKey="d1")], opts, others)[0]
                self.assertEqual((d.decision, d.reason, d.owner), ("keep", reason, ""))
            d = match.decide(self.index(own), [rec(dedupKey=digest)], opts,
                             [match.Other("bob", self.index([{**theirs, "checksum": digest}]), True)])[0]
            self.assertEqual((d.decision, d.tier, d.owner), ("trash", "exact", "bob"))

    def test_video_asset_without_google_duration_keep(self):
        video = asset(type="VIDEO", duration="0:00:03.00000")
        d = one(rec(), [video])
        self.assertEqual((d.decision, d.reason), ("keep", "duration_mismatch"))
        self.assertEqual(one(rec(isLivePhoto=True), [{**video, "livePhotoVideoId": "v"}]).decision, "trash")

    def test_unknown_size_of_an_original_photo_keep(self):
        for r, a in ((rec(size=None), asset()), (rec(), asset(exif={"fileSizeInByte": None})),
                     (rec(size=None, isOriginalQuality=None), asset())):
            d = one(r, [a])
            self.assertEqual((d.decision, d.reason), ("keep", "degraded"))
        self.assertEqual(one(rec(size=None, isOriginalQuality=False), [asset()]).decision, "trash")

    def test_two_assets_within_tolerance_keep(self):
        early, late = "2020-09-13T08:00:00.000Z", "2020-09-13T20:00:00.000Z"
        assets = [asset(id="a1", localDateTime=early, fileCreatedAt=early),
                  asset(id="a2", localDateTime=late, fileCreatedAt=late)]
        d = one(rec(), assets, date_tolerance_ms=86_400_000)
        self.assertEqual((d.decision, d.reason), ("keep", "near_miss"))
        self.assertEqual(one(rec(), assets[:1], date_tolerance_ms=86_400_000).decision, "trash")


class InImmich(unittest.TestCase):
    def _db(self, *assets):
        db = store.connect()
        for a in assets:
            store.add_asset(db, a)
        return db

    def test_checksum_hit(self):
        digest = hashlib.sha1(b"y").digest()
        a = asset(originalFileName="zzz.jpg", checksum=base64.b64encode(digest).decode())
        r = rec(dedupKey=base64.urlsafe_b64encode(digest).decode().rstrip("="), fileName="nope.jpg")
        self.assertEqual(match.in_immich(self._db(a), r), "checksum")

    def test_same_name_within_a_day_dims_differ(self):
        a = asset(exif={"exifImageWidth": 100, "exifImageHeight": 50})
        r = rec(timestamp=T + 3_600_000)
        self.assertEqual(match.in_immich(self._db(a), r), "name_time")

    def test_same_name_two_days_apart_missing(self):
        self.assertEqual(match.in_immich(self._db(asset()), rec(timestamp=T + 2 * 86_400_000)), "")

    def test_different_name_same_time_missing(self):
        self.assertEqual(match.in_immich(self._db(asset()), rec(fileName="OTHER.JPG")), "")

    def test_trashed_asset_missing(self):
        self.assertEqual(match.in_immich(self._db(asset(isTrashed=True)), rec()), "")

    def test_no_filename_no_checksum_missing(self):
        self.assertEqual(match.in_immich(self._db(asset()), rec(fileName=None, dedupKey=None)), "")


class DownloadPlan(unittest.TestCase):
    def test_download_plan_has_no_items_key(self):
        import json
        import tempfile
        from gphotos_immich_prune import report
        with tempfile.TemporaryDirectory() as d:
            path, table = report.write_missing([rec(), rec(mediaKey="m2", timestamp=T - 5)], "acct", {}, d, {})
            plan = json.load(open(path))
            self.assertNotIn("items", plan)
            self.assertEqual(plan["kind"], "download")
            self.assertEqual([x["mediaKey"] for x in plan["downloads"]], ["m2", "m1"])
            self.assertTrue(os.path.exists(os.path.join(d, "missing.csv")))

    def test_trash_plan_kind(self):
        import json
        import tempfile
        from gphotos_immich_prune import report
        with tempfile.TemporaryDirectory() as d:
            path = report.write_plan([], [], "acct", {}, d, {})
            self.assertEqual(json.load(open(path))["kind"], "trash")


class NearMissAndQuota(unittest.TestCase):
    NEAR = "2020-09-13T20:00:00.000Z"

    def test_near_miss_reported_not_trashed(self):
        d = one(rec(), [asset(localDateTime=self.NEAR, fileCreatedAt=self.NEAR)])
        self.assertEqual((d.decision, d.reason), ("keep", "near_miss"))

    def test_near_miss_trashed_with_tolerance(self):
        d = one(rec(), [asset(localDateTime=self.NEAR, fileCreatedAt=self.NEAR)],
                date_tolerance_ms=match.parse_tolerance("1d"))
        self.assertEqual((d.decision, d.tier), ("trash", "metadata_tolerance"))

    def test_near_miss_needs_same_dims(self):
        d = one(rec(), [asset(localDateTime=self.NEAR, fileCreatedAt=self.NEAR,
                              exif={"exifImageWidth": 100, "exifImageHeight": 100})],
                date_tolerance_ms=match.parse_tolerance("1d"))
        self.assertEqual(d.reason, "unmatched")

    def test_only_quota(self):
        free = rec(mediaKey="free", takesUpSpace=False)
        paid = rec(mediaKey="paid", takesUpSpace=True, fileName="IMG_0002.JPG")
        out = {d.media_key: d for d in run([free, paid], [asset(), asset(id="a2", originalFileName="IMG_0002.JPG")],
                                           only_quota=True)}
        self.assertEqual(out["paid"].decision, "trash")
        self.assertEqual((out["free"].decision, out["free"].reason), ("keep", "only_quota_free"))
        out = {d.media_key: d for d in run([free], [asset()])}
        self.assertEqual(out["free"].decision, "trash")



class IndexStaleTests(unittest.TestCase):
    NOW = __import__("datetime").datetime(2026, 1, 1, 12, 0, 0, tzinfo=__import__("datetime").timezone.utc)

    def test_fresh(self):
        self.assertFalse(immich.index_is_stale("2026-01-01T10:00:00Z", 6, self.NOW))

    def test_old(self):
        self.assertTrue(immich.index_is_stale("2026-01-01T05:00:00Z", 6, self.NOW))

    def test_missing(self):
        self.assertTrue(immich.index_is_stale(None, 6, self.NOW))
        self.assertTrue(immich.index_is_stale("", 6, self.NOW))

    def test_garbage(self):
        self.assertTrue(immich.index_is_stale("yesterday", 6, self.NOW))


class DurationParsing(unittest.TestCase):
    def test_v4_integer_milliseconds(self):
        self.assertEqual(store.parse_duration_s(11369), 11.369)

    def test_legacy_string(self):
        self.assertAlmostEqual(store.parse_duration_s("0:00:11.369000"), 11.369)

    def test_missing(self):
        self.assertIsNone(store.parse_duration_s(None))


class PagingTests(unittest.TestCase):
    def _run(self, pages, db=None, logs=None):
        from unittest import mock
        sent = []

        def fake_post(url, key, body, retries=3):
            sent.append(dict(body))
            return {"assets": pages[len(sent) - 1]}

        db = db or store.connect()
        log = logs.append if logs is not None else (lambda *_: None)
        env = {"IMMICH_URL": "http://immich.local:2283", "IMMICH_API_KEY": "k"}
        with mock.patch.object(immich, "_post", fake_post), mock.patch.dict(os.environ, env), \
                mock.patch.object(immich, "whoami", return_value=("u1", "Alice")):
            n = immich.refresh_index(db, log=log)
        return n, sent

    @staticmethod
    def _a(i):
        return {"id": f"a{i}", "originalFileName": f"IMG_{i}.JPG", "ownerId": "u1"}

    def test_cursor_paging(self):
        n, sent = self._run([
            {"items": [self._a(1)], "nextCursor": "c2", "nextPage": None},
            {"items": [self._a(2)], "nextCursor": None, "nextPage": None},
        ])
        self.assertEqual(n, 2)
        self.assertEqual(sent[1].get("cursor"), "c2")
        self.assertNotIn("page", sent[1])

    def test_page_fallback(self):
        n, sent = self._run([
            {"items": [self._a(1)], "nextPage": "2"},
            {"items": [self._a(2)], "nextPage": None},
        ])
        self.assertEqual(n, 2)
        self.assertEqual(sent[1].get("page"), 2)

    def test_repeated_page_aborts(self):
        with self.assertRaises(immich.ImmichError):
            self._run([
                {"items": [self._a(1)], "nextCursor": "c"},
                {"items": [self._a(1)], "nextCursor": "c"},
            ])

    def test_first_request_is_page_one(self):
        _, sent = self._run([{"items": [self._a(1)]}])
        self.assertEqual(sent[0].get("page"), 1)
        self.assertNotIn("cursor", sent[0])

    def test_absent_continuation_keys_end(self):
        n, sent = self._run([{"items": [self._a(1)]}])
        self.assertEqual((n, len(sent)), (1, 1))

    def test_missing_assets_key(self):
        from unittest import mock
        db = store.connect()
        env = {"IMMICH_URL": "http://immich.local:2283", "IMMICH_API_KEY": "k"}
        with mock.patch.object(immich, "_post", lambda *a, **k: {}), \
                mock.patch.object(immich, "whoami", return_value=("u1", "Alice")), \
                mock.patch.dict(os.environ, env):
            self.assertEqual(immich.refresh_index(db, log=lambda *_: None), 0)

    def test_empty_page_with_cursor_aborts(self):
        with self.assertRaises(immich.ImmichError):
            self._run([{"items": [], "nextCursor": "c"}] * 3)

    def test_repeated_cursor_with_new_items_aborts(self):
        with self.assertRaises(immich.ImmichError):
            self._run([
                {"items": [self._a(1)], "nextCursor": "c"},
                {"items": [self._a(2)], "nextCursor": "c"},
                {"items": [self._a(3)], "nextCursor": None},
            ])

    def test_full_final_page_warns(self):
        from unittest import mock
        logs = []
        with mock.patch.object(immich, "PAGE_SIZE", 2):
            self._run([{"items": [self._a(1), self._a(2)]}], logs=logs)
        self.assertTrue(any("WARNING" in m for m in logs))

    def test_stale_rows_dropped(self):
        db = store.connect()
        self._run([{"items": [self._a(1), self._a(2)]}], db=db)
        self._run([{"items": [self._a(2)]}], db=db)
        ids = [r[0] for r in db.execute("SELECT id FROM immich")]
        self.assertEqual(ids, ["a2"])


if __name__ == "__main__":
    unittest.main()
