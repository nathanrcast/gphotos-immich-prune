import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gphotos_immich_prune import albums, cli, store  # noqa: E402
from tests.test_match import asset, rec  # noqa: E402

NOON = "2020-09-13T18:00:00.000Z"


def album(key="g1", title="Trip", items=None, **kw):
    return dict(mediaKey=key, title=title, isShared=False, complete=True, items=items if items is not None else [rec()], **kw)


def target(id="i1", name="Trip", users=1, link=False):
    return {"id": id, "albumName": name, "albumUsers": [{}] * users, "hasSharedLink": link}


class FakeApi:
    def __init__(self, existing=()):
        self.albums, self.content = list(existing), {}

    def owned_albums(self):
        return self.albums

    def create_album(self, title):
        self.albums.append(target(f"new{len(self.albums)}", title))
        return self.albums[-1]["id"]

    def add_assets(self, album_id, ids):
        have = self.content.setdefault(album_id, set())
        out = [{"id": i, "success": i not in have, **({"error": "duplicate"} if i in have else {})} for i in ids]
        have.update(ids)
        return out


class AlbumTests(unittest.TestCase):
    def setUp(self):
        self.db = store.connect()
        self.addCleanup(self.db.close)

    def build(self, gs, existing=(), assets=None, **kw):
        for a in [asset()] if assets is None else assets:
            store.add_asset(self.db, a)
        return albums.build(self.db, gs, list(existing), **kw)

    def one(self, *a, **kw):
        return self.build(*a, **kw)[0]

    def test_create_then_rerun_adds_nothing(self):
        api, quiet = FakeApi(), lambda *_: None
        for action in ("create", "add"):
            p = self.build([album()], api.owned_albums())
            self.assertEqual(p[0].action, action)
            self.assertEqual(albums.apply(self.db, p, api, quiet), 0)
        self.assertEqual((len(api.albums), list(api.content.values())), (1, [{"a1"}]))

    def test_same_title_reused_but_not_if_shared(self):
        self.assertEqual(self.one([album()], [target(name="trip ")]).immich_id, "i1")
        self.assertEqual(self.one([album()], [target(users=2)]).action, "skip")
        self.assertEqual(self.one([album()], [target(link=True)]).action, "skip")

    def test_album_shared_after_first_copy_is_not_filled(self):
        api, quiet = FakeApi(), lambda *_: None
        albums.apply(self.db, self.build([album()], api.owned_albums()), api, quiet)
        iid = api.albums[0]["id"]
        for shared in (target(iid, users=2), target(iid, link=True)):
            p = self.one([album()], [shared])
            self.assertEqual((p.action, p.immich_id), ("skip", ""))

    def test_ambiguous_titles(self):
        self.assertEqual(self.one([album()], [target("i1"), target("i2")]).action, "skip")
        two = [album("g1"), album("g2")]
        self.assertEqual([p.action for p in self.build(two)], ["create", "create"])
        self.assertEqual([p.action for p in self.build(two, [target()])], ["skip", "skip"])

    def test_nothing_in_immich_creates_no_album(self):
        p = self.one([album()], assets=[])
        self.assertEqual((p.action, len(albums.missing_records([p]))), ("skip", 1))

    def test_near_date_needs_one_same_size_candidate(self):
        moved = dict(localDateTime=NOON, fileCreatedAt=NOON)
        match = lambda *a: self.one([album()], assets=a).items[0][1:]
        self.assertEqual(match(asset(**moved, exif={"exifImageWidth": 10})), ("ambiguous", ""))
        self.assertEqual(match(asset(**moved)), ("near_date", "a1"))
        self.assertEqual(match(asset(id="a2", **moved)), ("ambiguous", ""))

    def test_filters(self):
        gs = [album("g1", "A"), album("g2", "B")]
        self.assertEqual([p.title for p in self.build(gs, only=["a"])], ["A"])
        self.assertEqual([p.title for p in self.build(gs, exclude=["a"])], ["B"])
        with self.assertRaises(ValueError):
            self.build(gs, only=["typo"])

    def test_inventory_fills_name_by_dedup_key(self):
        a = album(items=[dict(mediaKey="albumkey", dedupKey="d1")])
        albums.fill_from_inventory([a], [rec()])
        self.assertEqual((a["items"][0]["fileName"], a["items"][0]["mediaKey"]), ("IMG_0001.JPG", "m1"))

    def test_cli_writes_only_with_apply(self):
        with tempfile.TemporaryDirectory() as d:
            src, dbp = os.path.join(d, "google-albums.json"), os.path.join(d, "c.db")
            shared = dict(album("g2", "Shared"), isShared=True)
            with open(src, "w") as fh:
                json.dump({"kind": "albums", "account": "x", "albums": [album(), shared]}, fh)
            db = store.connect(dbp)
            store.add_asset(db, asset())
            db.commit()
            api = FakeApi()
            argv = ["--db", dbp, "albums", src, "--out", d]
            with mock.patch.object(albums, "Api", lambda: api), mock.patch.object(cli, "_ensure_index", return_value=(None, None, None)), \
                    mock.patch("builtins.print"):
                self.assertEqual(cli.main(argv), 0)
                self.assertEqual(api.albums, [])
                self.assertEqual(cli.main(argv + ["--apply"]), 0)
            self.assertEqual([a["albumName"] for a in api.albums], ["Trip"])


if __name__ == "__main__":
    unittest.main()
