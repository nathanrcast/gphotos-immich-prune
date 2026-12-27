import functools
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gphotos_immich_prune import albums, cli, immich, match, store  # noqa: E402
from tests.test_match import T, asset, rec  # noqa: E402

URL = "http://immich.local:2283"
ALICE = ("alice-id", "Alice")
BOB = ("bob-id", "Bob")
KEYS = {"alice-key": ALICE, "bob-key": BOB}

# The cache schema before the index recorded owners.
OLD_SCHEMA = """
CREATE TABLE immich (
  id TEXT PRIMARY KEY,
  name TEXT, name_key TEXT, checksum BLOB,
  local_ms INTEGER, utc_ms INTEGER,
  width INTEGER, height INTEGER, size INTEGER, duration_s REAL, type TEXT,
  trashed INTEGER, offline INTEGER, live_video_id TEXT
);
CREATE INDEX immich_name ON immich(name_key);
CREATE INDEX immich_sum ON immich(checksum);
CREATE TABLE google (media_key TEXT PRIMARY KEY, data TEXT, year INTEGER);
CREATE TABLE decisions (media_key TEXT PRIMARY KEY, year INTEGER, data TEXT);
CREATE TABLE album_map (google_key TEXT PRIMARY KEY, immich_id TEXT);
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
"""


def owned(user, aid, **kw):
    return asset(id=aid, ownerId=user[0], **kw)


class FakeImmich:
    """Stands in for immich._request. `timeline` maps a key to the pages its search returns."""

    def __init__(self, timeline):
        self.timeline = timeline
        self.searches = 0

    def __call__(self, method, url, key, body=None, retries=3, perm="asset.read"):
        if url.endswith("/api/users/me"):
            uid, name = KEYS[key]
            return {"id": uid, "name": name, "email": "alice@example.com"}
        if url.endswith("/api/search/metadata"):
            self.searches += 1
            pages = self.timeline[key]
            i = body.get("page", 1) - 1
            page = pages[i]
            if isinstance(page, BaseException):
                raise page
            return {"assets": {"items": page, "nextPage": str(i + 2) if i + 1 < len(pages) else None}}
        if "/api/albums" in url:
            return []
        raise AssertionError(url)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.db_path = os.path.join(self.dir, "prune.db")
        self.out = os.path.join(self.dir, "out")
        self.inv = self.write("inv.json", {"account": "g", "records": [rec()]})
        self.api = FakeImmich({"alice-key": [[owned(ALICE, "a-own", originalFileName="OTHER.JPG")]],
                               "bob-key": [[owned(BOB, "b-own")]]})
        self.stdout = self.stderr = ""

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "w") as fh:
            json.dump(data, fh)
        return path

    def cli(self, *argv, key="alice-key", url=URL, request=None):
        env = {k: v for k, v in (("IMMICH_URL", url), ("IMMICH_API_KEY", key)) if v}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(immich, "_request", request or self.api), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            code = cli.main(["--db", self.db_path, *argv])
        self.stdout, self.stderr = out.getvalue(), err.getvalue()
        return code

    def match(self, **kw):
        if kw.get("key", "") is None:
            kw.setdefault("url", None)
        return self.cli("match", self.inv, "--out", self.out, **kw)

    def rows(self):
        db = sqlite3.connect(self.db_path)
        self.addCleanup(db.close)
        return sorted(db.execute("SELECT id, owner_id FROM immich"))

    def meta(self, key):
        db = sqlite3.connect(self.db_path)
        self.addCleanup(db.close)
        row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return row[0] if row else None

    def json_out(self, name):
        with open(os.path.join(self.out, name)) as fh:
            return json.load(fh)

    def report(self):
        with open(os.path.join(self.out, "report.csv")) as fh:
            return fh.read()


class OwnAssetsOnly(Case):
    def test_partner_asset_is_not_a_match(self):
        self.api.timeline["alice-key"][0].append(owned(BOB, "b-partner"))
        self.assertEqual(self.match(), 0)
        self.assertIn("unmatched", self.report())
        self.assertEqual(self.json_out("plan.json")["items"], [])
        self.assertEqual(self.rows(), [("a-own", "alice-id")])
        self.assertIn("skipped 1 assets", self.stdout)

    def test_asset_without_owner_is_not_indexed(self):
        self.api.timeline["alice-key"][0].append(asset(id="nobody"))
        self.assertEqual(self.match(), 0)
        self.assertEqual(self.json_out("plan.json")["items"], [])
        self.assertEqual(self.rows(), [("a-own", "alice-id")])

    def test_first_page_without_any_owner_raises(self):
        self.api.timeline["alice-key"] = [[asset(id="x"), asset(id="y")], [owned(ALICE, "a-own")]]
        self.assertEqual(self.match(), 1)
        self.assertIn("ownerId", self.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.out, "plan.json")))
        self.assertIsNone(self.meta("immich_indexed_at"))

    def test_row_that_stops_being_owned_is_deleted(self):
        self.assertEqual(self.cli("index"), 0)
        self.api.timeline["alice-key"] = [[owned(ALICE, "a2"), owned(BOB, "a-own")]]
        self.assertEqual(self.cli("index"), 0)
        self.assertEqual(self.rows(), [("a2", "alice-id")])
        self.assertIn("Immich index: 1 assets of Alice", self.stdout)

    def test_page_of_only_partner_assets_is_not_a_repeat(self):
        self.api.timeline["alice-key"] = [[owned(ALICE, "a-own")], [owned(BOB, "p1")], [owned(ALICE, "a2")]]
        self.assertEqual(self.cli("index"), 0)
        self.assertEqual([r[0] for r in self.rows()], ["a-own", "a2"])

    def test_albums_never_proposes_a_partner_asset(self):
        self.api.timeline["alice-key"][0].append(owned(BOB, "b-partner"))
        src = self.write("albums.json", {"kind": "albums", "account": "g", "albums": [
            {"mediaKey": "g1", "title": "Trip", "isShared": False, "complete": True, "items": [rec()]}]})
        self.assertEqual(self.cli("albums", src, "--out", self.out), 0)
        with open(os.path.join(self.out, "album-items.csv")) as fh:
            text = fh.read()
        self.assertIn("missing", text)
        self.assertNotIn("b-partner", text)
        self.assertEqual(self.json_out("download-plan.json")["immich"], {"userId": "alice-id", "userName": "Alice"})


class ExportDateAndScope(Case):
    def export(self, *dates):
        paths = []
        for i, date in enumerate(dates):
            inv = {"account": "g", "records": [rec(mediaKey=f"m{i}", tzOffset=12 * 3_600_000)]}
            if date:
                inv["exportedAt"] = date
            paths.append(self.write(f"inv{i}.json", inv))
        return paths

    def test_old_or_undated_export_warns_and_still_writes_the_plan(self):
        now = datetime.now(timezone.utc)
        fresh = now.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        old = (now - timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        for dates, warning, stored in (([fresh], "", fresh), ([old], "more than 7 days", old),
                                       ([None], "no export date", None), ([fresh, old], "more than 7 days", old),
                                       ([old, None], "no export date", None)):
            self.assertEqual(self.cli("match", *self.export(*dates), "--out", self.out), 0)
            self.assertEqual(self.json_out("plan.json")["exportedAt"], stored)
            if warning:
                self.assertIn(warning, self.stderr)
            else:
                self.assertNotIn("WARNING", self.stderr)

    def test_year_with_to_is_rejected(self):
        for cmd in ("match", "missing"):
            with self.assertRaises(SystemExit) as caught:
                self.cli(cmd, self.inv, "--year", "2020", "--to", "2020-03-01", "--out", self.out)
            self.assertEqual(caught.exception.code, 2)
        self.assertFalse(os.path.exists(self.out))

    def test_record_outside_the_range_still_claims(self):
        kept = rec(mediaKey="g1", dedupKey="x1", timestamp=T - 1000, inSharedAlbum=True)
        day = 86_400_000
        midnight = T - T % day + day
        iso = datetime.fromtimestamp((midnight - 1000) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.api.timeline["alice-key"] = [[owned(ALICE, "a1", localDateTime=iso, fileCreatedAt=iso)]]
        path = self.write("i.json", {"account": "g", "records": [
            {**kept, "timestamp": midnight - 1000}, rec(mediaKey="g2", dedupKey="x2", timestamp=midnight)]})
        first = datetime.fromtimestamp(midnight / 1000, timezone.utc).strftime("%Y-%m-%d")
        self.assertEqual(self.cli("match", path, "--from", first, "--out", self.out), 0)
        self.assertEqual(self.json_out("plan.json")["items"], [])
        self.assertIn("many_to_one", self.report())
        self.assertNotIn("g1", self.report())

    def test_tolerance_run_counts_records_without_a_filename(self):
        path = self.write("i.json", {"account": "g", "records": [
            rec(), rec(mediaKey="m2", fileName=None), rec(mediaKey="m3", fileName="")]})
        for extra, warned in ((["--date-tolerance", "1d"], True), ([], False)):
            self.assertEqual(self.cli("match", path, *extra, "--out", self.out), 0)
            self.assertEqual("2 record(s) have no filename" in self.stderr, warned)

    def test_date_range_edges(self):
        start = T - T % 86_400_000  # 2020-09-13T00:00
        records = [rec(mediaKey=k, timestamp=t) for k, t in
                   (("before", start - 1), ("first", start), ("last", start + 86_400_000 - 1),
                    ("after", start + 86_400_000))]
        path = self.write("i.json", {"account": "g", "records": records})
        self.cli("match", path, "--from", "2020-09-13", "--to", "2020-09-13", "--out", self.out)
        self.assertEqual(sorted(row.split(",")[5] for row in self.report().splitlines()[1:]), ["first", "last"])

    def test_date_range_is_local_time(self):
        [path] = self.export(None)  # 12:26 UTC on the 13th is 00:26 local on the 14th
        self.assertEqual(self.cli("match", path, "--from", "2020-09-14", "--to", "2020-09-14", "--out", self.out), 0)
        self.assertIn("m0", self.report())
        with self.assertRaises(SystemExit):
            self.cli("match", path, "--to", "2020-09-13", "--out", self.out)


class IndexBinding(Case):
    def build_as_bob(self):
        self.assertEqual(self.cli("index", key="bob-key"), 0)
        self.assertEqual(self.rows(), [("b-own", "bob-id")])
        self.api.searches = 0

    def test_other_user_reindexes_and_no_row_survives(self):
        self.build_as_bob()
        self.assertEqual(self.match(), 0)
        self.assertEqual(self.api.searches, 1)
        self.assertEqual(self.rows(), [("a-own", "alice-id")])
        self.assertEqual(self.json_out("plan.json")["items"], [])
        self.assertIn("index belongs to Bob", self.stdout)

    def test_missing_checks_the_owner(self):
        self.build_as_bob()
        self.assertEqual(self.cli("missing", self.inv, "--out", self.out), 0)
        self.assertEqual(len(self.json_out("download-plan.json")["downloads"]), 1)
        self.assertEqual(self.json_out("download-plan.json")["immich"], {"userId": "alice-id", "userName": "Alice"})

    def test_albums_checks_the_owner(self):
        self.build_as_bob()
        src = self.write("albums.json", {"kind": "albums", "account": "g", "albums": []})
        self.assertEqual(self.cli("albums", src, "--out", self.out), 0)
        self.assertEqual(self.rows(), [("a-own", "alice-id")])

    def test_other_server_reindexes(self):
        self.assertEqual(self.cli("index"), 0)
        self.api.searches = 0
        self.assertEqual(self.match(url="https://immich.local:2283"), 0)
        self.assertEqual(self.api.searches, 1)
        self.assertEqual(self.meta("immich_server"), "https://immich.local:2283")

    def test_same_user_and_server_is_reused(self):
        self.assertEqual(self.cli("index", url="http://immich.local:80"), 0)
        self.api.searches = 0
        self.assertEqual(self.match(url="HTTP://Immich.Local/"), 0)
        self.assertEqual(self.api.searches, 0)
        self.assertIn("reused", self.stdout)

    def test_offline_reuse_says_whose_it_is(self):
        self.build_as_bob()
        self.assertEqual(self.match(key=None), 0)
        self.assertEqual(self.api.searches, 0)
        self.assertIn("Bob (user bob-id) on http://immich.local:2283", self.stdout)
        plan = self.json_out("plan.json")
        self.assertEqual((plan["version"], plan["immich"]), (1, {"userId": "bob-id", "userName": "Bob"}))

    def test_index_without_recorded_owner_is_not_reused(self):
        self.build_as_bob()
        db = sqlite3.connect(self.db_path)
        db.execute("DELETE FROM meta WHERE k='immich_user_id'")
        db.commit()
        db.close()
        self.assertEqual(self.match(key=None), 1)
        self.assertFalse(os.path.exists(os.path.join(self.out, "plan.json")))

    def test_email_and_key_are_not_stored_or_printed(self):
        self.assertEqual(self.match(), 0)
        with open(self.db_path, "rb") as fh:
            blob = fh.read()
        for secret in ("alice@example.com", "alice-key"):
            self.assertNotIn(secret.encode(), blob)
            self.assertNotIn(secret, self.stdout + json.dumps(self.json_out("plan.json")))

    def test_credentials_in_the_url_are_not_recorded(self):
        self.assertEqual(immich.normalise_url("http://u:pw@immich.local:2283/"), URL)


class Refused(Case):
    def forbidden(self):
        def urlopen(req, timeout=None):
            if req.full_url.endswith("/api/users/me"):
                raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
            raise AssertionError(req.full_url)
        return mock.patch.object(immich._OPENER, "open", urlopen)

    def run_refused(self, *argv):
        with self.forbidden():
            self.assertEqual(self.cli(*argv, request=immich._request), 1)
        self.assertIn("user.read", self.stderr)
        for name in ("plan.json", "download-plan.json"):
            self.assertFalse(os.path.exists(os.path.join(self.out, name)))

    def test_no_user_read_with_a_fresh_index_writes_no_plan(self):
        self.assertEqual(self.cli("index"), 0)
        self.run_refused("match", self.inv, "--out", self.out)
        self.run_refused("missing", self.inv, "--out", self.out)
        src = self.write("albums.json", {"kind": "albums", "account": "g", "albums": []})
        with mock.patch.object(albums.Api, "owned_albums", return_value=[]):
            self.run_refused("albums", src, "--out", self.out)

    def test_no_user_read_with_no_index_writes_no_plan(self):
        self.run_refused("match", self.inv, "--out", self.out)
        self.run_refused("index")

    def test_user_without_id_is_refused(self):
        for res in ({}, {"name": "Alice"}, [], {"id": ""}, {"id": 5}):
            with mock.patch.object(immich, "_request", return_value=res):
                with self.assertRaises(immich.ImmichError):
                    immich.whoami(URL, "k")


class Interrupted(Case):
    def interrupted(self, key, pages):
        self.api.timeline[key] = pages
        env = {"IMMICH_URL": URL, "IMMICH_API_KEY": key}
        db = store.connect(self.db_path)
        with mock.patch.dict(os.environ, env), mock.patch.object(immich, "_request", self.api):
            with self.assertRaises(KeyboardInterrupt):
                immich.refresh_index(db, log=lambda *_: None)
        db.commit()
        db.close()

    def test_no_mix_of_owners_and_not_fresh(self):
        self.assertEqual(self.cli("index"), 0)
        self.interrupted("bob-key", [[owned(BOB, "b-own")], KeyboardInterrupt()])
        self.assertEqual(self.rows(), [("a-own", "alice-id")])
        self.assertEqual(self.meta("immich_user_id"), "alice-id")
        self.assertIsNone(self.meta("immich_indexed_at"))
        self.assertEqual(self.match(key=None), 1)
        self.api.searches = 0
        self.assertEqual(self.match(), 0)
        self.assertEqual(self.api.searches, 1)

    def test_rows_and_owner_commit_together(self):
        self.assertEqual(self.cli("index"), 0)
        real = store.set_meta

        def stop_midway(db, k, v):
            if k == "immich_user_name":
                raise KeyboardInterrupt
            real(db, k, v)

        with mock.patch.object(store, "set_meta", stop_midway):
            self.interrupted("bob-key", [[owned(BOB, "b-own")]])
        self.assertEqual(self.rows(), [("a-own", "alice-id")])
        self.assertEqual(self.meta("immich_user_id"), "alice-id")


class Upgrade(Case):
    def old_cache(self):
        db = sqlite3.connect(self.db_path)
        db.executescript(OLD_SCHEMA)
        db.execute("INSERT INTO immich (id, name, name_key) VALUES ('stale', 'IMG_0001.JPG', 'img_0001.jpg')")
        db.execute("INSERT INTO album_map VALUES ('g1', 'album-1')")
        db.execute("INSERT INTO decisions VALUES ('m1', 2020, '{}')")
        db.execute("INSERT INTO meta VALUES ('immich_indexed_at', '2099-01-01T00:00:00Z')")
        db.commit()
        db.close()

    def test_only_the_index_is_dropped(self):
        self.old_cache()
        db = store.connect(self.db_path)
        self.assertEqual(store.immich_count(db), 0)
        self.assertIsNone(store.get_meta(db, "immich_indexed_at"))
        self.assertEqual(list(db.execute("SELECT * FROM album_map")), [("g1", "album-1")])
        self.assertEqual(list(db.execute("SELECT * FROM decisions")), [("m1", 2020, "{}")])
        db.close()

    def test_rebuilt_once(self):
        self.old_cache()
        self.assertEqual(self.match(), 0)
        self.assertEqual(self.rows(), [("a-own", "alice-id")])
        self.api.searches = 0
        self.assertEqual(self.match(), 0)
        self.assertEqual((self.api.searches, self.rows()), (0, [("a-own", "alice-id")]))
        db = sqlite3.connect(self.db_path)
        self.assertEqual(list(db.execute("SELECT * FROM album_map")), [("g1", "album-1")])
        db.close()

class HalfSetEnvironment(Case):
    def run_half(self, missing, **kw):
        self.assertEqual(self.cli("index", key="bob-key"), 0)
        self.assertEqual(self.match(**kw), 1)
        self.assertIn(f"{missing} is not set", self.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.out, "plan.json")))

    def test_url_without_key(self):
        self.run_half("IMMICH_API_KEY", key="")

    def test_key_without_url(self):
        self.run_half("IMMICH_URL", url="")


class SwappedByAnotherRun(Case):
    def setUp(self):
        super().setUp()
        self.inv = self.write("inv.json", {"account": "g", "records": [
            rec(), rec(mediaKey="m2", dedupKey="d2", fileName="IMG_0002.JPG")]})
        self.api.timeline["alice-key"] = [[owned(ALICE, "a1"), owned(ALICE, "a2", originalFileName="IMG_0002.JPG")]]
        self.albums_file = self.write("albums.json", {"kind": "albums", "account": "g", "albums": [
            {"mediaKey": "g1", "title": "Trip", "isShared": False, "complete": True,
             "items": [rec(), rec(mediaKey="m2", dedupKey="d2", fileName="IMG_0002.JPG")]}]})
        self.blocked = []

    def bob_refreshes(self):
        db = store.connect(self.db_path)
        db.execute("PRAGMA busy_timeout = 50")
        env = {"IMMICH_URL": URL, "IMMICH_API_KEY": "bob-key"}
        try:
            with mock.patch.dict(os.environ, env):
                immich.refresh_index(db, log=lambda *_: None)
        finally:
            db.close()

    def swapping(self, owner, name):
        """Run Bob's refresh just before the first call of owner.name."""
        real = getattr(owner, name)
        done = []

        def wrapper(*a, **kw):
            if not done:
                done.append(True)
                try:
                    self.bob_refreshes()
                except sqlite3.OperationalError as e:
                    self.blocked.append(str(e))
            return real(*a, **kw)

        return mock.patch.object(owner, name, wrapper)

    def assert_refused(self, *argv):
        self.assertEqual(self.cli(*argv), 1)
        self.assertIn("another run changed the index", self.stderr)
        for name in ("plan.json", "download-plan.json"):
            self.assertFalse(os.path.exists(os.path.join(self.out, name)))

    def test_swap_before_matching(self):
        with self.swapping(cli, "_load_inventories"):
            self.assert_refused("match", self.inv, "--out", self.out)

    def test_swap_before_missing(self):
        with self.swapping(cli, "_load_inventories"):
            self.assert_refused("missing", self.inv, "--out", self.out)

    def test_swap_before_album_build(self):
        real = albums.Api.owned_albums

        def swap_then_list(api):
            self.bob_refreshes()
            return real(api)

        with mock.patch.object(albums.Api, "owned_albums", swap_then_list):
            self.assert_refused("albums", self.albums_file, "--out", self.out)

    def test_index_invalidated_before_matching(self):
        real = cli._load_inventories

        def invalidate(paths, prof=None):
            db = sqlite3.connect(self.db_path)
            db.execute("DELETE FROM meta WHERE k='immich_indexed_at'")
            db.commit()
            db.close()
            return real(paths, prof)

        with mock.patch.object(cli, "_load_inventories", invalidate):
            self.assert_refused("match", self.inv, "--out", self.out)

    def test_swap_mid_decide_is_locked_out(self):
        real = match.decide_one
        calls = []

        def swap_after_first(db, r, opts):
            calls.append(r)
            if len(calls) == 2:
                try:
                    self.bob_refreshes()
                except sqlite3.OperationalError as e:
                    self.blocked.append(str(e))
            return real(db, r, opts)

        with mock.patch.object(match, "decide_one", swap_after_first):
            self.assertEqual(self.match(), 0)
        self.assertEqual(self.blocked, ["database is locked"])
        plan = self.json_out("plan.json")
        self.assertEqual((plan["immich"]["userId"], len(plan["items"])), ("alice-id", 2))

    def test_swap_mid_missing_is_locked_out(self):
        self.assertEqual(self.cli("index"), 0)
        real = match.in_immich
        calls = []

        def swap_after_first(db, r):
            calls.append(r)
            if len(calls) == 2:
                try:
                    self.bob_refreshes()
                except sqlite3.OperationalError as e:
                    self.blocked.append(str(e))
            return real(db, r)

        with mock.patch.object(match, "in_immich", swap_after_first):
            self.assertEqual(self.cli("missing", self.inv, "--out", self.out), 0)
        self.assertEqual(self.blocked, ["database is locked"])
        self.assertEqual(self.json_out("download-plan.json")["downloads"], [])

    def test_swap_mid_album_build_is_locked_out(self):
        real = albums.match_item
        calls = []

        def swap_after_first(db, r):
            calls.append(r)
            if len(calls) == 2:
                try:
                    self.bob_refreshes()
                except sqlite3.OperationalError as e:
                    self.blocked.append(str(e))
            return real(db, r)

        with mock.patch.object(albums, "match_item", swap_after_first):
            self.assertEqual(self.cli("albums", self.albums_file, "--out", self.out), 0)
        self.assertEqual(self.blocked, ["database is locked"])
        self.assertEqual(self.json_out("download-plan.json")["downloads"], [])

    def test_swap_after_matching_keeps_the_verified_owner(self):
        with self.swapping(cli.report, "write_outputs"):
            self.assertEqual(self.match(), 0)
        self.assertEqual(self.meta("immich_user_id"), "bob-id")
        self.assertEqual(self.json_out("plan.json")["immich"]["userId"], "alice-id")
        self.assertIn("Alice", self.meta("decisions_owner"))

    def test_swap_after_missing_keeps_the_verified_owner(self):
        real = os.makedirs

        def swap_at_output(path, *a, **kw):
            if path == self.out:
                self.bob_refreshes()
            return real(path, *a, **kw)

        with mock.patch.object(cli.os, "makedirs", swap_at_output):
            self.assertEqual(self.cli("missing", self.inv, "--out", self.out), 0)
        self.assertEqual(self.meta("immich_user_id"), "bob-id")
        self.assertEqual(self.json_out("download-plan.json")["immich"]["userId"], "alice-id")

    def test_swap_after_album_build_keeps_the_verified_owner(self):
        with self.swapping(albums, "write_report"):
            self.assertEqual(self.cli("albums", self.albums_file, "--out", self.out), 0)
        self.assertEqual(self.meta("immich_user_id"), "bob-id")
        self.assertEqual(self.json_out("download-plan.json")["immich"]["userId"], "alice-id")

    def test_locked_database_is_one_clear_line(self):
        self.assertEqual(self.cli("index"), 0)
        other = sqlite3.connect(self.db_path)
        self.addCleanup(other.close)
        other.execute("BEGIN EXCLUSIVE")
        quick = functools.partial(sqlite3.connect, timeout=0.05)
        with mock.patch.object(store.sqlite3, "connect", quick):
            self.assertEqual(self.match(), 1)
        self.assertEqual(self.stderr.count("\n"), 1)
        self.assertIn("locked by another run", self.stderr)


class Secrets(Case):
    SECRET = "SECRETKEY"

    def urlopen(self, sent):
        def fake(req, timeout=None):
            sent.append(req.get_header("X-api-key"))
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        return mock.patch.object(immich._OPENER, "open", fake)

    def assert_hidden(self, *secrets):
        for s in secrets or (self.SECRET,):
            self.assertNotIn(s, self.stdout + self.stderr)

    def test_trailing_newlines_are_stripped(self):
        for end in ("\r", "\n", "\r\n"):
            sent = []
            with self.urlopen(sent):
                self.assertEqual(self.cli("index", key=self.SECRET + end, request=immich._request), 1)
            self.assertEqual(sent, [self.SECRET])
            self.assert_hidden()

    def test_embedded_control_or_non_ascii_is_rejected_unsent(self):
        for bad in ("SECRET\rKEY", "SECRET\nKEY", "SECRET\x01KEY", "SECRET\u00e9KEY"):
            sent = []
            with self.urlopen(sent):
                self.assertEqual(self.cli("index", key=bad, request=immich._request), 1)
            self.assertEqual(sent, [])
            self.assertIn("IMMICH_API_KEY contains", self.stderr)
            self.assert_hidden("SECRET")

    def test_http_client_message_never_carries_the_key(self):
        # Header validation runs before any connection is opened.
        with self.assertRaises(immich.ImmichError) as caught:
            immich._request("GET", "http://127.0.0.1:9/api/users/me", self.SECRET + "\r")
        self.assertNotIn(self.SECRET, str(caught.exception))

    def test_url_credentials_are_never_printed(self):
        for url in ("http://alice:hunter2@immich.local:2283", "http://alice:hunter2/x@immich.local",
                    "alice:hunter2@immich.local"):
            self.assertEqual(self.cli("index", url=url, request=immich._request), 1)
            self.assertIn("must not contain", self.stderr)
            self.assert_hidden("hunter2")


class OwnerShown(Case):
    def test_offline_reuse_and_summary_name_the_owner(self):
        self.assertEqual(self.cli("index"), 0)
        self.assertEqual(self.match(), 0)
        self.assertNotIn("offline", self.stdout)
        self.assertEqual(self.match(key=None), 0)
        self.assertIn("offline: not checked against a key", self.stdout)
        with open(os.path.join(self.out, "summary.txt")) as fh:
            self.assertIn("Immich index owner: Alice (user alice-id)", fh.readline())

    def test_report_names_the_owner_of_the_decisions(self):
        self.assertEqual(self.match(), 0)
        self.assertEqual(self.cli("index", key="bob-key"), 0)
        self.assertEqual(self.cli("report", "--out", self.out), 0)
        self.assertIn("Immich index owner: Alice", self.stdout)
        self.assertNotIn("Bob", self.stdout)

    def test_report_of_unowned_decisions_says_to_rematch(self):
        self.assertEqual(self.match(), 0)
        db = sqlite3.connect(self.db_path)
        db.execute("DELETE FROM meta WHERE k='decisions_owner'")
        db.commit()
        db.close()
        self.assertEqual(self.cli("report", "--out", self.out), 0)
        self.assertIn("not recorded", self.stdout)
        self.assertIn("re-run `match`", self.stdout)


class ReuseGuards(Case):
    def test_url_path_is_part_of_the_server(self):
        self.assertNotEqual(immich.normalise_url("http://h/a"), immich.normalise_url("http://h/b"))
        self.assertEqual(self.cli("index", url=URL + "/a"), 0)
        self.api.searches = 0
        self.assertEqual(self.match(url=URL + "/b"), 0)
        self.assertEqual(self.api.searches, 1)

    def test_user_without_a_recorded_server_is_not_reused(self):
        self.assertEqual(self.cli("index"), 0)
        db = sqlite3.connect(self.db_path)
        db.execute("DELETE FROM meta WHERE k='immich_server'")
        db.commit()
        db.close()
        self.assertEqual(self.match(key=None), 1)
        self.assertFalse(os.path.exists(os.path.join(self.out, "plan.json")))

    def test_empty_index_forces_a_refresh(self):
        self.api.timeline["alice-key"] = [[]]
        self.assertEqual(self.cli("index"), 0)
        self.api.timeline["alice-key"] = [[owned(ALICE, "a1")]]
        self.assertEqual(self.match(), 0)
        self.assertEqual(len(self.json_out("plan.json")["items"]), 1)

    def test_seen_page_under_a_new_cursor_aborts(self):
        pages = iter([("c1", "a1"), ("c2", "a1"), (None, "a2")])

        def post(url, key, body, retries=3):
            cursor, aid = next(pages)
            return {"assets": {"items": [owned(ALICE, aid)], "nextCursor": cursor}}

        with mock.patch.object(immich, "_post", post):
            self.assertEqual(self.cli("index"), 1)
        self.assertIn("already-seen page", self.stderr)


if __name__ == "__main__":
    unittest.main()
