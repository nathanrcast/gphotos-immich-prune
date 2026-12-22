import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gphotos_immich_prune import albums, cli, immich, store  # noqa: E402
from tests.test_match import asset, rec  # noqa: E402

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
        env = {"IMMICH_URL": url, "IMMICH_API_KEY": key} if key else {}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(immich, "_request", request or self.api), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            code = cli.main(["--db", self.db_path, *argv])
        self.stdout, self.stderr = out.getvalue(), err.getvalue()
        return code

    def match(self, **kw):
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
        return mock.patch("urllib.request.urlopen", urlopen)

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
        for res in ({}, {"name": "Alice"}, [], {"id": ""}):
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


if __name__ == "__main__":
    unittest.main()
