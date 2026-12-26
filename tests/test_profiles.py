import contextlib
import csv
import functools
import http.server
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gphotos_immich_prune import albums, cli, immich, match, profiles, store  # noqa: E402
from tests.test_match import asset, rec  # noqa: E402

URL = "http://immich.local:2283"
OTHER_URL = "http://other.local:2283"
USERS = {"alice-secret": ("alice-id", "Alice"), "bob-secret": ("bob-id", "Bob"),
         "carol-secret": ("carol-id", "Carol")}
GOOGLE = "alice@example.com"


def section(name, url=URL, **kw):
    fields = {"google": f"{name}@example.com", "immich_url": url, "key_env": f"IMMICH_API_KEY_{name.upper()}", **kw}
    return f"[{name}]\n" + "".join(f"{k} = {v}\n" for k, v in fields.items() if v is not None)


ENV = {f"IMMICH_API_KEY_{n.upper()}": f"{n}-secret" for n in ("alice", "bob", "carol")}


class FakeImmich:
    """Stands in for immich._request; `holds` maps a key to its assets."""

    def __init__(self):
        self.holds = {k: [asset(id=f"{uid}-other", ownerId=uid, originalFileName="OTHER.JPG")]
                      for k, (uid, _) in USERS.items()}
        self.users = dict(USERS)
        self.permissions = {k: ["asset.read", "user.read"] for k in USERS}
        self.down = set()
        self.calls = []

    def give(self, key, aid=None, **kw):
        uid = self.users[key][0]
        self.holds[key].append(asset(id=aid or f"{uid}-copy", ownerId=uid, **kw))

    def __call__(self, method, url, key, body=None, retries=3, perm="asset.read"):
        self.calls.append((url, key))
        if key in self.down:
            raise immich.ImmichError("cannot reach Immich: down")
        if url.endswith("/api/users/me"):
            uid, name = self.users[key]
            return {"id": uid, "name": name, "email": GOOGLE}
        if url.endswith("/api/api-keys/me"):
            return {"permissions": self.permissions[key]}
        if url.endswith("/api/search/metadata"):
            return {"assets": {"items": self.holds[key], "nextPage": None}}
        if "/api/albums" in url:
            return []
        raise AssertionError(url)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.api = FakeImmich()
        self.env = dict(ENV)
        self.stdout = self.stderr = ""
        self.ini(section("alice"), section("bob"))
        self.inventory([rec()])

    def ini(self, *sections, path="profiles.ini"):
        with open(path, "w") as fh:
            fh.write("\n".join(sections))

    def write(self, path, data):
        with open(path, "w") as fh:
            json.dump(data, fh)
        return path

    def inventory(self, records, account=GOOGLE, path="inv.json"):
        return self.write(path, {"account": account, "records": records})

    def cli(self, *argv, request=None):
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(immich, "_request", request or self.api), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            try:
                code = cli.main(list(argv))
            except SystemExit as e:
                code = 1
                print(e, file=err)
        self.stdout, self.stderr = out.getvalue(), err.getvalue()
        return code

    def match(self, *extra, who="alice", inv="inv.json"):
        return self.cli("match", inv, "--profile", who, *extra)

    def read(self, path):
        with open(path) as fh:
            return fh.read()

    def plan(self, who="alice"):
        return json.loads(self.read(f"out/{who}/plan.json"))

    def rows(self, who="alice"):
        with open(f"out/{who}/report.csv") as fh:
            return list(csv.DictReader(fh))

    def outcome(self, who="alice"):
        return [(r["decision"], r["reason"], r["owner"]) for r in self.rows(who)]

    def bound(self, who="alice"):
        with contextlib.closing(sqlite3.connect(f".cache/{who}/prune.db")) as db:
            return dict(db.execute("SELECT k, v FROM meta")).get("immich_user_id")

    def set_meta(self, who, key, value):
        with contextlib.closing(sqlite3.connect(f".cache/{who}/prune.db")) as db, db:
            if value is None:
                db.execute("DELETE FROM meta WHERE k=?", (key,))
            else:
                db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))

    def age(self, who):
        self.set_meta(who, "immich_indexed_at", "2000-01-01T00:00:00Z")

    def accept(self, **bob):
        self.ini(section("alice", accept_from="bob"), section("bob", **bob))

    def assert_refused(self, message, *argv):
        self.assertEqual(self.cli(*(argv or ("match", "inv.json", "--profile", "alice"))), 1, self.stdout)
        self.assertIn(message, self.stderr)
        for name in ("plan.json", "download-plan.json"):
            self.assertFalse(os.path.exists(f"out/alice/{name}"))


class Loading(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "profiles.ini")
            with open(path, "w") as fh:
                fh.write(text)
            return profiles.load(path)

    def rejected(self, message, *sections, hidden=()):
        with self.assertRaises(ValueError) as caught:
            self.load("\n".join(sections))
        self.assertIn(message, str(caught.exception))
        for secret in hidden:
            self.assertNotIn(secret, str(caught.exception))

    def test_valid_file(self):
        got = self.load(section("alice", accept_from="bob, carol,bob") + section("bob", URL + "/") + section("carol"))
        self.assertEqual(got["alice"].accept_from, ("bob", "carol"))
        self.assertEqual((got["bob"].accept_from, got["bob"].immich_url), ((), URL))
        self.assertEqual([(p.name, a) for p, a in profiles.others(got, got["bob"])],
                         [("alice", False), ("carol", False)])

    def test_others_list_accepted_first_in_the_listed_order(self):
        got = self.load(section("alice", accept_from="dave,bob") + section("bob") + section("carol") + section("dave"))
        self.assertEqual([(p.name, a) for p, a in profiles.others(got, got["alice"])],
                         [("dave", True), ("bob", True), ("carol", False)])

    def test_same_google_account(self):
        self.rejected("same google account", section("alice"), section("bob", google="ALICE@example.com"))

    def test_google_is_one_address(self):
        self.rejected("one account address", section("alice", google="alice@example.com bob@example.com"))

    def test_same_immich_as(self):
        got = self.load(section("alice", same_immich_as="bob") + section("bob", URL + "/"))
        self.assertEqual(got["alice"].same_immich_as, "bob")
        for name in ("alice", "dave"):
            self.rejected("must name one other profile", section("alice", same_immich_as=name), section("bob"))
        self.rejected("another immich_url", section("alice", same_immich_as="bob"), section("bob", OTHER_URL))

    def test_unknown_and_self_accept_from(self):
        self.rejected("unknown profile carol", section("alice", accept_from="carol"))
        self.rejected("names itself", section("alice", accept_from="alice"))
        pasted = "q" * 43
        self.rejected("unknown profile", section("alice", accept_from=pasted), hidden=(pasted,))

    def test_missing_and_unknown_fields(self):
        for field in ("google", "immich_url", "key_env"):
            self.rejected(f"missing {field}", section("alice", **{field: None}))
            self.rejected(f"missing {field}", section("alice", **{field: ""}))
        self.rejected("unknown field", section("alice", accept_form="bob"), section("bob"))

    def test_key_env_that_is_not_a_name_is_not_echoed(self):
        for pasted in ("SECRET-KEY+abc/def=", "1SECRETKEY", "SECRET KEY"):
            self.rejected("never the key itself", section("alice", key_env=pasted), hidden=("SECRET",))

    def test_key_shaped_like_a_name_is_not_echoed_later(self):
        pasted = "aB3dSecretLookingValue"
        p = self.load(section("alice", key_env=pasted))["alice"]
        self.assertNotIn(pasted, p.key_label)
        self.assertIn("[alice]", p.key_label)
        with mock.patch.dict(os.environ, {pasted: "bad\x01"}), self.assertRaises(immich.ImmichError) as caught:
            p.key()
        self.assertNotIn(pasted, str(caught.exception))

    def test_unsafe_names(self):
        for name in ("..", ".", "a/b", "a\\b", "../alice", "al ice", "-a", "a.b", "x" * 33, "al\u00efce"):
            self.rejected("may only use", section("alice").replace("[alice]", f"[{name}]"))

    def test_case_only_duplicate(self):
        self.rejected("differ only in case", section("alice"), section("Alice", google="x@example.com"))

    def test_default_section_and_empty_file(self):
        self.rejected("[DEFAULT] section", "[DEFAULT]\naccept_from = bob\n", section("alice"), section("bob"))
        self.rejected("no profiles", "")

    def test_parse_errors_never_quote_the_line(self):
        for text in ("SECRETLINE\n", section("alice") + "SECRETLINE\n", section("alice") + section("alice"),
                     section("alice") + "google = SECRETLINE\n"):
            self.rejected("not a valid profiles file", text, hidden=("SECRETLINE",))

    def test_urls(self):
        for url in ("immich.local:2283", "ftp://immich.local", "http://", "http://u:SECRET@immich.local",
                    "http://immich.local?k=SECRET", "http://immich.local#SECRET", "http://immich.local:SECRET",
                    "http://immich.local/a b"):
            self.rejected("immich_url must be", section("alice", url), hidden=("SECRET",))

    def test_one_variable_never_serves_two_servers(self):
        self.rejected("share a key_env but not a server", section("alice", key_env="K"),
                      section("bob", OTHER_URL, key_env="K"))
        self.rejected("share a key_env but not a server", section("alice", key_env="K"),
                      section("bob", OTHER_URL, key_env="k"))
        self.load(section("alice", key_env="K") + section("bob", URL + "/", key_env="K"))


class Selection(Case):
    def test_profile_picks_account_cache_and_output(self):
        self.api.give("alice-secret")
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.outcome(), [("trash", "matched", "")])
        self.assertEqual(self.bound(), "alice-id")
        self.assertEqual(self.plan()["immich"], {"userId": "alice-id", "userName": "Alice"})
        item = self.plan()["items"][0]
        self.assertEqual((item["owner"], item["immichId"]), ("", "alice-id-copy"))
        self.assertEqual((self.plan()["version"], self.plan()["kind"]), (1, "trash"))
        self.assertFalse(os.path.exists(".cache/prune.db"))
        self.assertNotIn("WARNING", self.stdout)

    def test_profiles_path(self):
        os.rename("profiles.ini", "family.ini")
        self.assert_refused("no profiles file")
        self.assertEqual(self.match("--profiles", "family.ini"), 0, self.stderr)

    def test_unknown_profile_touches_nothing(self):
        for name in ("../bob", "Alice", ""):
            self.assert_refused("no such profile", "match", "inv.json", "--profile", name)
        self.assertEqual(self.api.calls, [])
        self.assertFalse(os.path.exists(".cache"))

    def test_profiles_without_profile(self):
        self.assert_refused("--profiles needs --profile", "match", "inv.json", "--profiles", "profiles.ini")

    def test_db_cannot_override_the_profile_cache(self):
        self.assertEqual(self.match(who="bob", inv=self.inventory([rec()], "bob@example.com", "bob.json")), 0)
        self.assert_refused("--db can't be combined", "--db", ".cache/bob/prune.db", "match", "inv.json",
                            "--profile", "alice")

    def test_inventory_of_another_account(self):
        for account in ("bob@example.com", None, ""):
            self.inventory([rec()], account)
            self.assert_refused("not from the Google account of profile alice")
        self.inventory([rec()], "ALICE@example.com")
        self.assertEqual(self.match(), 0, self.stderr)

    def test_every_inventory_is_checked(self):
        second = self.inventory([rec(mediaKey="m2")], None, "second.json")
        self.assert_refused("second.json is not from", "match", "inv.json", second, "--profile", "alice")
        self.assert_refused("second.json is not from", "missing", "inv.json", second, "--profile", "alice")

    def test_albums_export_and_inventory_of_another_account(self):
        def export(account):
            return self.write("albums.json", {"kind": "albums", "account": account, "albums": []})

        export("bob@example.com")
        self.assert_refused("album export is not from", "albums", "albums.json", "--profile", "alice")
        export(None)
        self.assert_refused("album export is not from", "albums", "albums.json", "--profile", "alice")
        export(GOOGLE)
        self.inventory([rec()], None)
        self.assert_refused("inv.json is not from", "albums", "albums.json", "--inventory", "inv.json",
                            "--profile", "alice")

    def test_without_profile_an_unlisted_account_is_unchanged(self):
        self.env = {"IMMICH_URL": URL, "IMMICH_API_KEY": "alice-secret"}
        self.inventory([rec()], "dave@example.com")
        self.assertEqual(self.cli("match", "inv.json"), 0, self.stderr)
        self.assertEqual(json.loads(self.read("plan.json"))["items"], [])
        self.assertTrue(os.path.exists(".cache/prune.db"))

    def test_immich_variables_are_ignored_with_a_notice(self):
        self.env.update(IMMICH_URL=OTHER_URL, IMMICH_API_KEY="bob-secret")
        self.api.give("alice-secret")
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertIn("IMMICH_URL and IMMICH_API_KEY ignored", self.stdout)
        self.assertEqual(self.bound(), "alice-id")
        self.assertEqual({url.split("/api/")[0] for url, _ in self.api.calls}, {URL})

    def test_immich_variables_never_stand_in_for_the_profile_key(self):
        del self.env["IMMICH_API_KEY_ALICE"]
        self.env.update(IMMICH_URL=URL, IMMICH_API_KEY="alice-secret")
        self.assert_refused("IMMICH_API_KEY_ALICE is not set")
        self.assertNotIn("alice-secret", [k for _, k in self.api.calls])
        for argv in (("index",), ("albums", self.write("a.json", {"kind": "albums", "account": GOOGLE, "albums": []}))):
            self.assert_refused("IMMICH_API_KEY_ALICE is not set", *argv, "--profile", "alice")

    def test_albums_needs_the_key_even_with_a_fresh_index(self):
        self.assertEqual(self.match(), 0)
        self.write("a.json", {"kind": "albums", "account": GOOGLE, "albums": []})
        os.remove("out/alice/plan.json")
        del self.env["IMMICH_API_KEY_ALICE"]
        self.assert_refused("IMMICH_API_KEY_ALICE is not set", "albums", "a.json", "--profile", "alice")

    def test_each_key_goes_only_to_its_own_server(self):
        self.ini(section("alice", accept_from="bob"), section("bob", OTHER_URL), section("carol"))
        self.assertEqual(self.match("--refresh-index"), 0, self.stderr)
        self.assertEqual({(url.split("/api/")[0], key) for url, key in self.api.calls},
                         {(URL, "alice-secret"), (OTHER_URL, "bob-secret"), (URL, "carol-secret")})


class Binding(Case):
    def test_another_users_key_is_refused_and_nothing_changes(self):
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        before = self.read_db()
        self.env["IMMICH_API_KEY_ALICE"] = "bob-secret"
        for argv in (("index",), ("match", "inv.json"), ("match", "inv.json", "--refresh-index"),
                     ("missing", "inv.json")):
            self.assert_refused("another Immich user", *argv, "--profile", "alice")
        self.assertEqual(self.read_db(), before)

    def read_db(self):
        with contextlib.closing(sqlite3.connect(".cache/alice/prune.db")) as db:
            return list(db.iterdump())

    def test_index_command_alone_refuses(self):
        self.assertEqual(self.cli("index", "--profile", "alice"), 0)
        before = self.read_db()
        db = store.connect(".cache/alice/prune.db")
        with self.assertRaises(immich.ImmichError), mock.patch.object(immich, "_request", self.api):
            immich.refresh_index(db, config=(URL, "bob-secret"), pinned=True)
        db.close()
        self.assertEqual(self.read_db(), before)

    def test_bound_by_another_run_during_the_first_refresh(self):
        real = immich.iter_pages

        def pages(url, key):
            self.set_meta("alice", "immich_user_id", "bob-id")
            yield from real(url, key)

        with mock.patch.object(immich, "iter_pages", pages):
            self.assert_refused("another Immich user", "index", "--profile", "alice")
        self.assertEqual(self.bound(), "bob-id")

    def test_bound_by_another_run_during_a_match(self):
        real = immich.iter_pages

        def pages(url, key):
            self.set_meta("alice", "immich_user_id", "carol-id")
            yield from real(url, key)

        with mock.patch.object(immich, "iter_pages", pages):
            self.assert_refused("another Immich user")
        self.assertEqual(self.bound(), "carol-id")

    def test_same_user_on_a_new_address_is_reindexed(self):
        self.assertEqual(self.match(), 0)
        self.ini(section("alice", OTHER_URL), section("bob"))
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertIn("refreshed", self.stdout)

    def test_offline_reuses_only_its_own_index_and_says_so(self):
        self.api.give("alice-secret")
        self.assertEqual(self.match(), 0)
        self.env = {}
        self.api.calls = []
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.api.calls, [])
        self.assertIn("offline: not checked against a key", self.read("out/alice/summary.txt").splitlines()[0])
        self.assertEqual(self.outcome(), [("trash", "matched", "")])

    def test_offline_refuses_an_index_of_another_server(self):
        self.assertEqual(self.match(), 0)
        os.remove("out/alice/plan.json")
        self.ini(section("alice", OTHER_URL), section("bob"))
        self.env = {}
        self.assert_refused("another server than the profile's")

    def test_offline_needs_a_fresh_index(self):
        self.env = {}
        self.assert_refused("IMMICH_API_KEY_ALICE is not set")


class OtherAccounts(Case):
    def setUp(self):
        super().setUp()
        self.api.give("bob-secret")

    def test_copy_only_in_bobs_account(self):
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.outcome(), [("keep", "other_account", "bob")])
        self.assertIn("bob", self.rows()[0]["note"])
        self.assertIn("other_account", self.read("out/alice/summary.txt"))
        self.assertEqual(self.plan()["items"], [])
        self.assertNotIn("WARNING", self.stdout)
        self.accept()
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.outcome(), [("trash", "matched", "bob")])
        item = self.plan()["items"][0]
        self.assertEqual((item["owner"], item["immichId"]), ("bob", "bob-id-copy"))
        self.assertEqual(self.plan()["immich"]["userId"], "alice-id")
        for text in (self.stdout, self.read("out/alice/summary.txt")):
            self.assertIn("WARNING: 1 item(s) marked trash rest on a copy in another account (bob: 1)", text)
            self.assertIn("copies accepted from bob = Bob (user bob-id)", text)
        self.assertEqual(self.cli("report", "--profile", "alice"), 0, self.stderr)
        self.assertIn("accepted from bob", self.stdout)
        self.assertIn("(bob: 1)", self.stdout)

    def test_shared_and_unowned_stay_kept(self):
        self.accept()
        for kw, reason in (({"inSharedAlbum": True}, "shared_album"), ({"isOwned": False}, "not_owned")):
            self.inventory([rec(**kw)])
            self.assertEqual(self.match(), 0, self.stderr)
            self.assertEqual(self.outcome(), [("keep", reason, "")])

    def test_accepted_account_that_is_stale_and_unreachable(self):
        self.accept()
        self.assertEqual(self.match(), 0)
        os.remove("out/alice/plan.json")
        self.age("bob")
        self.api.down.add("bob-secret")
        self.assert_refused("copies from bob are accepted")
        self.assert_refused("copies from bob are accepted", "missing", "inv.json", "--profile", "alice")

    def test_accepted_account_with_no_key_and_a_stale_index(self):
        self.accept()
        self.assertEqual(self.match(), 0)
        os.remove("out/alice/plan.json")
        self.age("bob")
        del self.env["IMMICH_API_KEY_BOB"]
        self.assert_refused("IMMICH_API_KEY_BOB is not set")

    def test_age_limit_applies_to_other_accounts(self):
        self.accept()
        self.assertEqual(self.match(), 0)
        self.age("bob")
        self.api.holds["bob-secret"] = []
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.outcome(), [("keep", "unmatched", "")])

    def test_accepted_offline_is_labelled(self):
        self.accept()
        self.assertEqual(self.match(), 0)
        del self.env["IMMICH_API_KEY_BOB"]
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertRegex(self.read("out/alice/summary.txt"), r"accepted from bob = .*offline: not checked")

    def test_accepted_key_of_another_user(self):
        self.accept()
        self.assertEqual(self.match(), 0)
        os.remove("out/alice/plan.json")
        self.env["IMMICH_API_KEY_BOB"] = "carol-secret"
        self.assert_refused("another Immich user")
        self.assertEqual(self.bound("bob"), "bob-id")

    def test_unaccepted_account_that_cannot_be_read_is_skipped(self):
        self.api.down.add("bob-secret")
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertIn("bob's account was not checked", self.stdout)
        self.assertIn("not checked: bob", self.read("out/alice/summary.txt"))
        self.assertEqual(self.outcome(), [("keep", "unmatched", "")])

    def test_missing_counts_only_accepted_copies(self):
        downloads = lambda: len(json.loads(self.read("out/alice/download-plan.json"))["downloads"])
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.api.calls = []
        self.assertEqual(self.cli("missing", "inv.json", "--profile", "alice"), 0, self.stderr)
        self.assertEqual(downloads(), 1)
        self.assertNotIn("bob-secret", [k for _, k in self.api.calls])
        self.accept()
        self.assertEqual(self.cli("missing", "inv.json", "--profile", "alice"), 0, self.stderr)
        self.assertEqual(downloads(), 0)

    def test_albums_use_own_assets_only(self):
        self.accept()
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.api.calls = []
        self.write("albums.json", {"kind": "albums", "account": GOOGLE, "albums": [
            {"mediaKey": "g1", "title": "Trip", "isShared": False, "complete": True, "items": [rec()]}]})
        self.assertEqual(self.cli("albums", "albums.json", "--profile", "alice"), 0, self.stderr)
        self.assertNotIn("bob-id-copy", self.read("out/alice/album-items.csv"))
        self.assertIn("missing", self.read("out/alice/album-items.csv"))
        self.assertNotIn("bob-secret", [k for _, k in self.api.calls])


class LockedWhileMatching(Case):
    """Every index a decision can come from is held in one read transaction."""

    def setUp(self):
        super().setUp()
        self.accept()
        self.ini(section("alice", accept_from="bob"), section("bob"), section("carol"))
        self.records = [rec(), rec(mediaKey="m2", dedupKey="d2", fileName="IMG_0002.JPG")]
        self.inventory(self.records)

    def refresh(self, who):
        db = store.connect(f".cache/{who}/prune.db")
        db.execute("PRAGMA busy_timeout = 20")
        try:
            immich.refresh_index(db, log=lambda *_: None, config=(URL, f"{who}-secret"))
        except sqlite3.OperationalError as e:
            return str(e)
        finally:
            db.close()

    def during(self, owner, name, *argv):
        real, calls, results = getattr(owner, name), [], {}

        def wrapper(*a):
            calls.append(a)
            if len(calls) == 2:
                results.update({who: self.refresh(who) for who in ("alice", "bob", "carol")
                                if os.path.exists(f".cache/{who}/prune.db")})
            return real(*a)

        with mock.patch.object(owner, name, wrapper):
            self.assertEqual(self.cli(*argv, "--profile", "alice"), 0, self.stderr)
        return results

    def test_match_locks_every_index(self):
        locked = "database is locked"
        self.assertEqual(self.during(match, "decide_one", "match", "inv.json"),
                         {"alice": locked, "bob": locked, "carol": locked})

    def test_missing_locks_own_and_accepted(self):
        got = self.during(match, "in_immich", "missing", "inv.json")
        self.assertEqual((got["alice"], got["bob"]), ("database is locked", "database is locked"))

    def test_swap_of_another_index_before_matching(self):
        real = cli._others
        for who in ("bob", "carol"):
            def swap(*a, who=who, **kw):
                found = real(*a, **kw)
                self.set_meta(who, "immich_indexed_at", "2001-01-01T00:00:00Z")
                return found

            with mock.patch.object(cli, "_others", swap):
                self.assert_refused("another run changed the index")


class ProfilesCheck(Case):
    def check(self, *extra):
        return self.cli("profiles", "check", *extra)

    def test_all_usable_and_index_age(self):
        self.assertEqual(self.check(), 0, self.stdout)
        self.assertIn("Immich user: Alice", self.stdout)
        self.assertIn("index: not built yet", self.stdout)
        self.assertFalse(os.path.exists(".cache"))
        self.assertEqual(self.match(), 0)
        self.assertEqual(self.check("--profile", "alice"), 0)
        self.assertIn("index: 0.0 h old", self.stdout)
        self.assertNotIn("Bob", self.stdout)

    def test_permissions(self):
        self.api.permissions["alice-secret"] = ["asset.read", "user.read", "asset.delete"]
        self.assertEqual(self.check(), 0)
        self.assertIn("unneeded permissions: asset.delete", self.stdout)
        self.assertIn("for `albums` also missing: album.read, album.create, albumAsset.create", self.stdout)
        self.api.permissions["alice-secret"] = ["all"]
        self.assertEqual(self.check(), 0)
        self.assertIn("unneeded permissions: all", self.stdout)
        self.assertNotIn("missing", self.stdout.split("[bob]")[0])
        self.api.permissions["alice-secret"] = ["user.read"]
        self.assertEqual(self.check(), 1)
        self.assertIn("missing permissions: asset.read", self.stdout)
        self.api.permissions["alice-secret"] = ["asset.read"]
        self.assertEqual(self.check(), 1)
        self.assertNotIn("Immich user: Alice", self.stdout)

    def test_unusable(self):
        self.assertEqual(self.match(), 0)
        self.env["IMMICH_API_KEY_ALICE"] = "carol-secret"
        del self.env["IMMICH_API_KEY_BOB"]
        self.assertEqual(self.check(), 1)
        self.assertIn("another Immich user", self.stdout)
        self.assertIn("IMMICH_API_KEY_BOB is not set", self.stdout)
        self.env = dict(ENV)
        self.api.down.add("bob-secret")
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.stdout.count("status: ok"), 1)

    def test_permission_list_of_the_wrong_shape(self):
        for res in ({}, [], {"permissions": "all"}, {"permissions": [1]}):
            with mock.patch.object(immich, "_request", return_value=res), self.assertRaises(immich.ImmichError):
                immich.key_permissions(URL, "k")


class SameImmichUser(Case):
    REFUSAL = "profiles alice and bob are the same Immich user"

    def setUp(self):
        super().setUp()
        self.api.give("bob-secret")
        self.write("a.json", {"kind": "albums", "account": GOOGLE, "albums": []})

    def bind_bob(self):
        self.assertEqual(self.cli("index", "--profile", "bob"), 0, self.stderr)

    def wrong_key(self):
        self.env["IMMICH_API_KEY_ALICE"] = "bob-secret"

    def test_bobs_key_in_alices_variable_at_first_use(self):
        self.wrong_key()
        self.assertEqual(self.cli("profiles", "check"), 1)
        self.assertEqual(self.stdout.count("status: UNUSABLE"), 2, self.stdout)
        self.assertIn(self.REFUSAL, self.stdout)
        self.assert_refused(self.REFUSAL)
        self.assertIn("IMMICH_API_KEY_ALICE or IMMICH_API_KEY_BOB", self.stderr)
        self.assertIn("same_immich_as = bob", self.stderr)
        self.assertIsNone(self.bound())

    def test_check_of_one_profile_still_sees_the_others_keys(self):
        self.wrong_key()
        self.assertEqual(self.cli("profiles", "check", "--profile", "alice"), 1)
        self.assertIn(self.REFUSAL, self.stdout)

    def test_every_command_refuses_before_binding(self):
        self.bind_bob()
        self.wrong_key()
        for argv in (("match", "inv.json"), ("missing", "inv.json"), ("albums", "a.json"), ("index",)):
            self.assert_refused(self.REFUSAL, *argv, "--profile", "alice")
            self.assertIsNone(self.bound())

    def test_missing_compares_with_accepted_keys(self):
        self.accept()
        self.wrong_key()
        self.assert_refused(self.REFUSAL, "missing", "inv.json", "--profile", "alice")
        self.assertIsNone(self.bound())

    def test_two_addresses_of_one_server_do_not_hide_it(self):
        self.ini(section("alice"), section("bob", OTHER_URL))
        self.wrong_key()
        self.assert_refused(self.REFUSAL)

    def test_first_binding_names_the_user_once(self):
        self.env = {"IMMICH_API_KEY_ALICE": "bob-secret"}
        line = "profile alice is now bound to Immich user Bob (user bob-id)"
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.assertIn(line, self.stdout)
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.assertNotIn("now bound", self.stdout)
        self.env = {**ENV, "IMMICH_API_KEY_ALICE": "bob-secret"}
        self.assert_refused(self.REFUSAL)

    def test_match_announces_its_binding(self):
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertIn("profile alice is now bound to Immich user Alice", self.stdout)
        self.assertIn("[bob] Immich index refreshed", self.stdout)
        self.assertIn("profile bob is now bound to Immich user Bob", self.stdout)
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertNotIn("now bound", self.stdout)

    def test_offline_compares_the_caches(self):
        self.assertEqual(self.match(), 0, self.stderr)
        os.remove("out/alice/plan.json")
        self.set_meta("alice", "immich_user_id", "bob-id")
        self.env = {}
        self.assert_refused(self.REFUSAL)

    def test_either_profile_may_declare_it(self):
        self.wrong_key()
        for alice, bob in (({"same_immich_as": "bob"}, {}), ({}, {"same_immich_as": "alice"})):
            self.ini(section("alice", **alice), section("bob", **bob))
            self.assertEqual(self.match(), 0, self.stderr)
            self.assertEqual(self.outcome(), [("trash", "matched", "")])
            self.assertEqual(self.cli("profiles", "check"), 0, self.stdout)

    def test_one_person_with_two_google_accounts(self):
        self.ini(section("alice", key_env="K"), section("bob", key_env="K", same_immich_as="alice"))
        self.env = {"K": "alice-secret"}
        self.api.give("alice-secret")
        self.inventory([rec()], "bob@example.com", "bob.json")
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.match(who="bob", inv="bob.json"), 0, self.stderr)
        self.assertEqual(len(self.plan("bob")["items"]), 1)

    def three(self, links):
        self.env = {"K": "alice-secret"}
        self.ini(*(section(n, key_env="K", same_immich_as=links.get(n)) for n in ("alice", "bob", "carol")))
        for name in ("alice", "bob", "carol"):
            self.inventory([rec()], f"{name}@example.com", f"{name}.json")
            self.assertEqual(self.match(who=name, inv=f"{name}.json"), 0, self.stderr)
        self.assertEqual(self.cli("profiles", "check"), 0, self.stdout)

    def test_a_chain_of_links_is_one_group(self):
        self.three({"alice": "bob", "bob": "carol"})

    def test_a_chain_pointing_the_other_way(self):
        self.three({"bob": "alice", "carol": "bob"})

    def test_all_naming_one_profile_is_one_group(self):
        self.three({"bob": "alice", "carol": "alice"})

    def declare(self):
        self.ini(section("alice", same_immich_as="bob"), section("bob"))

    FALSE = ("same_immich_as says profiles alice and bob are one Immich user, but alice is Alice (user alice-id) "
             "and bob is Bob (user bob-id)")

    def test_a_false_declaration_with_the_other_key(self):
        self.declare()
        self.assert_refused(self.FALSE)
        self.assertIsNone(self.bound())
        self.assertEqual(self.cli("profiles", "check"), 1)
        self.assertEqual(self.stdout.count("status: UNUSABLE"), 2, self.stdout)
        self.assertIn(self.FALSE, self.stdout)

    def test_a_false_declaration_with_the_other_cache(self):
        self.bind_bob()
        self.declare()
        del self.env["IMMICH_API_KEY_BOB"]
        for argv in (("match", "inv.json"), ("missing", "inv.json"), ("albums", "a.json"), ("index",)):
            self.assert_refused(self.FALSE, *argv, "--profile", "alice")
            self.assertIsNone(self.bound())

    def test_a_declaration_about_an_unknown_user_carries_on(self):
        self.declare()
        del self.env["IMMICH_API_KEY_BOB"]
        self.assertEqual(self.cli("missing", "inv.json", "--profile", "alice"), 0, self.stderr)
        self.assertEqual(self.bound(), "alice-id")

    def test_a_false_link_further_along_the_chain(self):
        self.env["IMMICH_API_KEY_BOB"] = "alice-secret"
        self.ini(section("alice", same_immich_as="bob"), section("bob", same_immich_as="carol"), section("carol"))
        self.assert_refused("profiles alice and carol are one Immich user")

    def test_twins_among_the_other_accounts(self):
        three = (section("bob"), section("carol"))
        self.env["IMMICH_API_KEY_CAROL"] = "bob-secret"
        self.ini(section("alice"), *three)
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.stdout.count("account was not checked"), 2)
        os.remove("out/alice/plan.json")
        self.ini(section("alice", accept_from="bob"), *three)
        self.assert_refused("profiles bob and carol are the same Immich user")


class DeleteAdvice(Case):
    """Only the profile whose own key differs from its cache is ever told to delete it."""

    def assert_no_delete_advice(self, text):
        for word in ("delete", "prune.db"):
            self.assertNotIn(word, text)

    def test_right_cache_wrong_key_of_another_profile(self):
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.env["IMMICH_API_KEY_BOB"] = "alice-secret"
        self.inventory([rec()], "bob@example.com", "bob.json")
        self.assertEqual(self.match(who="bob", inv="bob.json"), 1)
        self.assertIn("IMMICH_API_KEY_BOB or IMMICH_API_KEY_ALICE, then run `profiles check`", self.stderr)
        self.assert_no_delete_advice(self.stderr)
        self.assertEqual(self.cli("profiles", "check"), 1)
        self.assert_no_delete_advice(self.stdout)

    def test_wrong_cache_of_another_profile(self):
        self.env = {"IMMICH_API_KEY_ALICE": "bob-secret"}  # Bob's own key unset, or this is refused at once
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.env = dict(ENV)
        self.inventory([rec()], "bob@example.com", "bob.json")
        self.assertEqual(self.match(who="bob", inv="bob.json"), 1)
        self.assertIn("then run `profiles check`", self.stderr)
        self.assert_no_delete_advice(self.stderr)
        path = os.path.realpath(".cache/alice/prune.db")
        for argv in (("index",), ("match", "inv.json")):
            self.assert_refused(f"delete {path} (this also drops its album links and stored decisions)",
                                *argv, "--profile", "alice")
            self.assertIn("If the key is right, this cache was bound by a wrong one", self.stderr)
        self.assertEqual(self.cli("profiles", "check"), 1)
        alice, bob = self.stdout.split("\n[bob]\n")
        self.assertIn("delete .cache/alice/prune.db", alice)
        self.assert_no_delete_advice(bob)

    def test_false_declaration_gives_no_delete_advice(self):
        self.ini(section("alice", same_immich_as="bob"), section("bob"))
        self.assert_refused("then run `profiles check`")
        self.assert_no_delete_advice(self.stderr)


class UnreadableCache(Case):
    UNREADABLE = "the cache of profile bob can't be read"

    def setUp(self):
        super().setUp()
        self.assertEqual(self.cli("index", "--profile", "bob"), 0, self.stderr)
        self.write("a.json", {"kind": "albums", "account": GOOGLE, "albums": []})

    @contextlib.contextmanager
    def broken(self, how):
        path = ".cache/bob/prune.db"
        if how == "corrupt":
            with open(path, "rb") as fh:
                good = fh.read()
            with open(path, "wb") as fh:
                fh.write(b"not a database, just bytes " * 100)
            try:
                yield
            finally:
                with open(path, "wb") as fh:
                    fh.write(good)
            return
        with contextlib.closing(sqlite3.connect(path)) as other:
            other.execute("BEGIN EXCLUSIVE")
            quick = functools.partial(sqlite3.connect, timeout=0.01)
            with mock.patch.object(store.sqlite3, "connect", quick):
                yield

    def test_unrelated_profile_is_noted_and_the_run_goes_on(self):
        for how in ("locked", "corrupt"):
            with self.broken(how):
                for argv in (("match", "inv.json"), ("missing", "inv.json"), ("albums", "a.json"), ("index",)):
                    self.assertEqual(self.cli(*argv, "--profile", "alice"), 0, self.stderr)
                    self.assertEqual(self.stdout.count(f"note: alice couldn't be compared with bob: {self.UNREADABLE}"), 1,
                                     self.stdout)

    def test_accepted_or_linked_profile_is_an_error(self):
        for ini in ((section("alice", accept_from="bob"), section("bob")),
                    (section("alice", same_immich_as="bob"), section("bob")),
                    (section("alice"), section("bob", same_immich_as="alice"))):
            self.ini(*ini)
            for how in ("locked", "corrupt"):
                with self.broken(how):
                    for argv in (("match", "inv.json"), ("missing", "inv.json"), ("albums", "a.json"), ("index",)):
                        self.assert_refused(self.UNREADABLE, *argv, "--profile", "alice")
                        self.assertFalse(os.path.exists(".cache/alice/prune.db") and self.bound())

    def test_accepted_by_another_account_only_is_a_note(self):
        self.ini(section("alice", accept_from="carol"), section("bob"), section("carol", accept_from="bob"))
        with self.broken("corrupt"):
            self.assertEqual(self.match(), 0, self.stderr)

    def test_check_lists_everyone(self):
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        for how in ("locked", "corrupt"):
            for ini, alice in (((section("alice"), section("bob"), section("carol")), "status: ok"),
                               ((section("alice", accept_from="bob"), section("bob"), section("carol")), "status: UNUSABLE"),
                               ((section("alice", same_immich_as="bob"), section("bob"), section("carol")), "status: UNUSABLE")):
                self.ini(*ini)
                self.env["IMMICH_API_KEY_BOB"] = "alice-secret" if "same_immich_as" in ini[0] else "bob-secret"
                with self.broken(how):
                    self.assertEqual(self.cli("profiles", "check"), 1, self.stderr)
                blocks = self.stdout.split("[")[1:]
                self.assertEqual([b.split("]")[0] for b in blocks], ["alice", "bob", "carol"])
                self.assertIn(alice, blocks[0])
                self.assertEqual(blocks[0].count(self.UNREADABLE), 1, blocks[0])
                self.assertIn("index: unreadable", blocks[1])
                self.assertIn("status: UNUSABLE", blocks[1])
                self.assertIn("status: ok", blocks[2])


class OneLookupPerRun(Case):
    def lookups(self, key):
        return sum(url.endswith("/api/users/me") and k == key for url, k in self.api.calls)

    def test_each_user_is_asked_once(self):
        self.assertEqual(self.match(), 0, self.stderr)
        self.api.calls = []
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual((self.lookups("alice-secret"), self.lookups("bob-secret")), (1, 1))
        self.api.calls = []
        self.assertEqual(self.cli("profiles", "check"), 0, self.stdout)
        self.assertEqual((self.lookups("alice-secret"), self.lookups("bob-secret")), (1, 1))

    def test_a_failure_is_not_retried(self):
        self.api.down.add("bob-secret")
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.lookups("bob-secret"), 1)
        self.assertIn("bob's account was not checked", self.stdout)
        self.api.calls = []
        self.assertEqual(self.cli("profiles", "check"), 1)
        self.assertEqual(self.lookups("bob-secret"), 1)

    def test_a_timeout_is_remembered_too(self):
        real = self.api.__call__

        def slow(method, url, key, *a, **kw):
            if key == "bob-secret":
                self.api.calls.append((url, key))
                raise TimeoutError("timed out")
            return real(method, url, key, *a, **kw)

        self.assertEqual(self.cli("match", "inv.json", "--profile", "alice", request=slow), 0, self.stderr)
        self.assertEqual(self.lookups("bob-secret"), 1)
        self.assertEqual(self.cli("profiles", "check", request=slow), 1, self.stderr)
        alice, bob = self.stdout.split("\n[bob]\n")
        self.assertIn("status: ok", alice)
        self.assertIn("timed out", bob)
        self.assertIn("status: UNUSABLE", bob)


class FirstUse(Case):
    """Before a profile is bound, nothing but the other keys can show that its own key is the wrong one."""

    REFUSAL = SameImmichUser.REFUSAL
    UNREADABLE = UnreadableCache.UNREADABLE
    broken = UnreadableCache.broken
    COMMANDS = (("match", "inv.json"), ("missing", "inv.json"), ("albums", "a.json", "--apply"), ("index",))

    def setUp(self):
        super().setUp()
        self.api.give("bob-secret")
        self.write("a.json", {"kind": "albums", "account": GOOGLE, "albums": [
            {"mediaKey": "g1", "title": "Trip", "isShared": False, "complete": True, "items": [rec()]}]})
        self.writes = []

    def fake(self, method, url, key, *a, **kw):
        if method in ("PUT", "POST") and "/api/albums" in url:
            self.writes.append((method, key))
            return {"id": "new"} if method == "POST" else []
        return self.api(method, url, key, *a, **kw)

    def refused_unbound(self, message):
        for argv in self.COMMANDS:
            self.assertEqual(self.cli(*argv, "--profile", "alice", request=self.fake), 1, self.stdout)
            self.assertIn(message, self.stderr)
            self.assertIsNone(self.bound())
        self.assertEqual(self.writes, [])
        for name in ("plan.json", "download-plan.json"):
            self.assertFalse(os.path.exists(f"out/alice/{name}"))

    def test_every_set_key_is_compared(self):
        self.env["IMMICH_API_KEY_ALICE"] = "bob-secret"
        self.refused_unbound(self.REFUSAL)

    def test_an_unreadable_cache_cannot_hide_a_wrong_key(self):
        self.assertEqual(self.cli("index", "--profile", "bob"), 0, self.stderr)
        self.env = {"IMMICH_API_KEY_ALICE": "bob-secret"}
        for how in ("locked", "corrupt"):
            with self.broken(how):
                self.refused_unbound(self.UNREADABLE)
                self.assertEqual(self.cli("profiles", "check"), 1)
                self.assertIn("status: UNUSABLE", self.stdout.split("\n[bob]\n")[0])

    def test_an_unreadable_cache_is_only_a_note_once_the_key_told_us(self):
        self.assertEqual(self.cli("index", "--profile", "bob"), 0, self.stderr)
        with self.broken("corrupt"):
            self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
            self.assertIn("couldn't be compared with bob", self.stdout)
            del self.env["IMMICH_API_KEY_BOB"]
            self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
            self.assertIn("couldn't be compared with bob", self.stdout)

    def test_once_bound_only_match_reads_every_key(self):
        self.ini(section("alice", accept_from="carol"), section("bob"), section("carol"))
        self.assertEqual(self.match(), 0, self.stderr)
        for argv, keys in ((("index",), {"alice"}), (("albums", "a.json"), {"alice"}),
                           (("missing", "inv.json"), {"alice", "carol"}),
                           (("match", "inv.json"), {"alice", "bob", "carol"})):
            self.api.calls = []
            self.assertEqual(self.cli(*argv, "--profile", "alice"), 0, self.stderr)
            self.assertEqual({key.split("-")[0] for _, key in self.api.calls}, keys, argv)

    def test_first_use_asks_each_at_its_own_server(self):
        self.ini(section("alice"), section("bob", OTHER_URL))
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.assertEqual({(url.split("/api/")[0], key) for url, key in self.api.calls},
                         {(URL, "alice-secret"), (OTHER_URL, "bob-secret")})

    def test_an_unreachable_server_is_noted_on_first_use(self):
        self.api.down.add("bob-secret")
        note = "note: couldn't ask which Immich user bob's key belongs to, so it wasn't compared: cannot reach"
        for argv in (("index",), ("missing", "inv.json"), ("albums", "a.json"), ("match", "inv.json")):
            shutil.rmtree(".cache", ignore_errors=True)
            self.assertEqual(self.cli(*argv, "--profile", "alice"), 0, self.stderr)
            self.assertIn(note, self.stdout, argv)
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertNotIn(note, self.stdout)

    def test_a_lookup_that_may_wait_is_announced_first(self):
        self.api.down.add("bob-secret")
        asking = "asking bob's server which Immich user the key belongs to"
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.assertEqual(self.stdout.count(asking), 1)
        self.assertLess(self.stdout.index(asking), self.stdout.index("note: couldn't ask"))
        self.assertNotIn("asking alice's", self.stdout)

    def test_binding_an_accepted_account_compares_every_key_too(self):
        self.ini(section("alice", accept_from="bob"), section("bob"), section("carol"))
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.env["IMMICH_API_KEY_BOB"] = "carol-secret"
        for argv in (("missing", "inv.json"), ("match", "inv.json")):
            self.assert_refused("profiles bob and carol are the same Immich user", *argv, "--profile", "alice")
            self.assertIsNone(self.bound("bob"))


class ForgottenProfile(Case):
    def setUp(self):
        super().setUp()
        self.env = {"IMMICH_URL": URL, "IMMICH_API_KEY": "alice-secret", **ENV}
        self.inventory([rec()], "BOB@example.com", "bob.json")
        self.inventory([rec()], "dave@example.com", "dave.json")
        for name, account in (("a-bob.json", "bob@example.com"), ("a-dave.json", "dave@example.com")):
            self.write(name, {"kind": "albums", "account": account, "albums": []})

    def test_a_listed_account_needs_its_profile(self):
        for argv, path in ((("match", "bob.json"), "bob.json"), (("missing", "bob.json"), "bob.json"),
                           (("match", "dave.json", "bob.json"), "bob.json"), (("albums", "a-bob.json"), "a-bob.json"),
                           (("albums", "a-dave.json", "--inventory", "bob.json"), "bob.json")):
            self.assert_refused(f"profiles.ini lists the Google account of {path} under profile bob; add --profile bob",
                                *argv)
        self.assert_refused("add --profile bob", "--db", "other.db", "match", "bob.json")
        self.assertEqual(self.api.calls, [])
        self.assertFalse(os.path.exists(".cache"))

    def test_unlisted_accounts_and_other_commands_are_unchanged(self):
        self.inventory([rec()], None, "nobody.json")
        for argv in (("match", "dave.json"), ("missing", "dave.json"), ("albums", "a-dave.json"),
                     ("match", "nobody.json"), ("index",), ("report",)):
            self.assertEqual(self.cli(*argv), 0, self.stderr)
        os.remove("profiles.ini")
        self.assertEqual(self.cli("match", "bob.json"), 0, self.stderr)

    def test_a_profiles_file_that_cannot_be_read_is_not_ignored(self):
        self.ini("not an ini")
        for argv in (("match", "dave.json"), ("missing", "dave.json"), ("albums", "a-dave.json")):
            self.assert_refused("not a valid profiles file", *argv)
        os.remove("profiles.ini")
        os.symlink("gone.ini", "profiles.ini")
        self.assert_refused("no profiles file", "match", "dave.json")
        self.assertEqual(self.api.calls, [])


class CopiedCache(Case):
    """The cache used without profiles, copied into one profile's folder to keep its album links."""

    def setUp(self):
        super().setUp()
        self.api.give("alice-secret")
        env, self.env = self.env, {"IMMICH_URL": URL, "IMMICH_API_KEY": "alice-secret"}
        self.assertEqual(self.cli("index"), 0, self.stderr)
        self.env = env
        with contextlib.closing(sqlite3.connect(".cache/prune.db")) as db, db:
            db.execute("INSERT INTO album_map VALUES ('g1', 'album-1')")
        os.makedirs(".cache/alice")
        shutil.copy(".cache/prune.db", ".cache/alice/prune.db")

    def links(self):
        with contextlib.closing(sqlite3.connect(".cache/alice/prune.db")) as db:
            return list(db.execute("SELECT * FROM album_map"))

    def used(self, word):
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertIn(f"Immich index {word}", self.stdout)
        self.assertEqual(self.outcome(), [("trash", "matched", "")])
        self.assertEqual((self.bound(), self.links()), ("alice-id", [("g1", "album-1")]))

    def test_reused_when_fresh(self):
        self.used("reused")

    def test_rebuilt_when_stale_or_from_an_older_version(self):
        self.age("alice")
        self.used("refreshed")
        with contextlib.closing(sqlite3.connect(".cache/alice/prune.db")) as db:
            db.execute("PRAGMA user_version = 0")
        self.used("refreshed")

    def test_refused_for_another_users_key(self):
        self.env["IMMICH_API_KEY_ALICE"] = "carol-secret"
        self.assert_refused("another Immich user than the profile's index")
        self.assertEqual((self.bound(), self.links()), ("alice-id", [("g1", "album-1")]))


class GoogleBinding(Case):
    MESSAGE = "belongs to Google account alice@example.com"

    def setUp(self):
        super().setUp()
        self.api.give("alice-secret")
        self.albums = {"kind": "albums", "account": GOOGLE, "albums": []}
        self.write("a.json", self.albums)

    def stored(self):
        with contextlib.closing(sqlite3.connect(".cache/alice/prune.db")) as db:
            return dict(db.execute("SELECT k, v FROM meta")).get("google_account")

    def swap(self):
        self.ini(section("alice", google="bob@example.com"), section("bob", google=GOOGLE))
        self.inventory([rec()], "bob@example.com")
        self.write("a.json", dict(self.albums, account="bob@example.com"))

    def test_swapped_google_accounts(self):
        self.assertEqual(self.match(), 0, self.stderr)
        os.remove("out/alice/plan.json")
        self.swap()
        for argv in (("match", "inv.json"), ("missing", "inv.json"), ("albums", "a.json"), ("index",), ("report",)):
            self.assert_refused(self.MESSAGE, *argv, "--profile", "alice")
        self.assertIn("use a new profile name", self.stderr)
        self.assertEqual(self.cli("profiles", "check", "--profile", "alice"), 1)
        self.assertIn(self.MESSAGE, self.stdout)

    def test_each_command_that_accepts_an_export_binds_it(self):
        for argv in (("match", "inv.json"), ("missing", "inv.json"), ("albums", "a.json")):
            with contextlib.suppress(FileNotFoundError):
                os.remove(".cache/alice/prune.db")
            self.assertEqual(self.cli(*argv, "--profile", "alice"), 0, self.stderr)
            self.assertEqual(self.stored(), GOOGLE)

    def test_case_does_not_matter(self):
        self.assertEqual(self.match(), 0, self.stderr)
        self.ini(section("alice", google="ALICE@example.com"), section("bob"))
        self.assertEqual(self.match(), 0, self.stderr)

    def test_a_typo_is_not_locked_in(self):
        self.ini(section("alice", google="alise@example.com"), section("bob"))
        self.assertEqual(self.cli("index", "--profile", "alice"), 0, self.stderr)
        self.assert_refused("not from the Google account")
        self.assertIsNone(self.stored())
        self.ini(section("alice"), section("bob"))
        self.assertEqual(self.match(), 0, self.stderr)

    def test_bound_by_another_run_meanwhile(self):
        real = cli._load_inventories

        def bound_first(paths, prof=None):
            self.set_meta("alice", "google_account", "carol@example.com")
            return real(paths, prof)

        with mock.patch.object(cli, "_load_inventories", bound_first):
            self.assert_refused("belongs to Google account carol@example.com")

    def test_accepted_account_with_another_google_account(self):
        self.accept()
        self.inventory([rec()], "bob@example.com", "bob.json")
        self.assertEqual(self.match(who="bob", inv="bob.json"), 0, self.stderr)
        self.accept(google="carol@example.com")
        self.assert_refused("copies from bob are accepted")

    def test_report_names_the_account(self):
        self.assertEqual(self.match(), 0, self.stderr)
        self.assertEqual(self.cli("report", "--profile", "alice"), 0, self.stderr)
        self.assertIn("Google account: alice@example.com", self.stdout)


class MissingWithAcceptedAccounts(Case):
    LATER = "2020-09-13T15:00:00.000Z"

    def setUp(self):
        super().setUp()
        self.accept()

    def missing(self):
        self.assertEqual(self.cli("missing", "inv.json", "--profile", "alice"), 0, self.stderr)
        return len(json.loads(self.read("out/alice/download-plan.json"))["downloads"])

    def test_a_different_photo_of_bobs_does_not_hide_alices(self):
        self.api.give("bob-secret", localDateTime=self.LATER, fileCreatedAt=self.LATER)
        self.assertEqual(self.missing(), 1)
        self.assertNotIn("not listed", self.stdout)

    def test_a_good_copy_of_bobs_is_reported_per_owner(self):
        self.api.give("bob-secret")
        self.assertEqual(self.missing(), 0)
        self.assertIn("not listed because bob holds a copy: 1", self.stdout)

    def test_the_same_bytes_count(self):
        self.inventory([rec(dedupKey="AQEBAQEBAQEBAQEBAQEBAQEBAQE")])
        self.api.give("bob-secret", originalFileName="renamed.jpg", checksum="AQEBAQEBAQEBAQEBAQEBAQEBAQE=")
        self.assertEqual(self.missing(), 0)

    def test_the_loose_test_stays_for_the_own_library(self):
        self.api.give("alice-secret", localDateTime=self.LATER, fileCreatedAt=self.LATER)
        self.assertEqual(self.missing(), 0)
        self.assertNotIn("not listed", self.stdout)


class ProfilesFolder(Case):
    def test_cache_and_pin_stay_with_the_profiles_file(self):
        self.assertEqual(self.match(), 0, self.stderr)
        home = os.getcwd()
        os.mkdir("elsewhere")
        os.chdir("elsewhere")
        self.addCleanup(os.chdir, home)
        argv = ("match", "../inv.json", "--profile", "alice", "--profiles", "../profiles.ini")
        self.assertEqual(self.cli(*argv), 0, self.stderr)
        self.assertNotIn("now bound", self.stdout)
        self.assertFalse(os.path.exists(".cache"))
        self.assertTrue(os.path.exists("out/alice/plan.json"))
        self.env["IMMICH_API_KEY_ALICE"] = "carol-secret"
        self.assertEqual(self.cli(*argv), 1)
        self.assertIn("another Immich user", self.stderr)


class NoSecrets(Case):
    def test_no_key_in_output_or_files(self):
        self.accept()
        self.api.give("bob-secret")
        self.api.down.add("carol-secret")
        self.ini(section("alice", accept_from="bob"), section("bob"), section("carol"))
        seen = ""
        for argv in (("match", "inv.json"), ("missing", "inv.json"), ("index",), ("report",), ("profiles", "check")):
            self.cli(*argv, "--profile", "alice")
            seen += self.stdout + self.stderr
        self.cli("profiles", "check")
        seen += self.stdout + self.stderr
        for root, _, files in os.walk("."):
            for name in files:
                with open(os.path.join(root, name), "rb") as fh:
                    seen += fh.read().decode("latin-1")
        for key in USERS:
            self.assertNotIn(key, seen)


class Redirect(unittest.TestCase):
    def serve(self, handler):
        server = http.server.HTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_redirect_is_refused_before_the_key_is_sent_on(self):
        reached, status = [], []

        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                reached.append(self.headers.get("x-api-key"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"id": "u"}')

            do_POST = do_GET

            def log_message(self, *a):
                pass

        target = self.serve(Target)

        class Front(Target):
            def do_GET(self):
                self.send_response(status[-1])
                self.send_header("Location", target + "/api/users/me?SECRET-LOCATION")
                self.end_headers()

            do_POST = do_GET

        front = self.serve(Front)
        for code in (301, 302, 303, 307, 308):
            status.append(code)
            for method in ("GET", "POST"):
                body = {} if method == "POST" else None
                with self.assertRaises(immich.ImmichError) as caught:
                    immich._request(method, front + "/api/users/me", "SECRETKEY", body)
                self.assertIn(f"HTTP {code}", str(caught.exception))
                self.assertIn("final address", str(caught.exception))
                self.assertNotIn("SECRET", str(caught.exception))
        self.assertEqual(reached, [])


if __name__ == "__main__":
    unittest.main()
