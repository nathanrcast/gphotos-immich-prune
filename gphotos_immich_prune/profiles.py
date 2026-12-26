"""profiles.ini: one Google account tied to one Immich account, its key variable, cache and output folder.

Errors never repeat a value that could be a pasted API key.
"""
import configparser
import os
import re
import sqlite3
import urllib.parse
from dataclasses import dataclass

from . import immich, store

FILE = "profiles.ini"
REQUIRED = ("google", "immich_url", "key_env")
OPTIONAL = ("accept_from", "same_immich_as")
# Short and without dots or separators: a name becomes a directory, and an API key pasted here fails it.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PRINTABLE_VARIABLE = re.compile(r"[A-Z][A-Z0-9_]*")

NEEDED = ("asset.read", "user.read")
ALBUMS = ("album.read", "album.create", "albumAsset.create")


@dataclass
class Profile:
    name: str
    google: str
    immich_url: str
    key_env: str
    accept_from: tuple = ()
    same_immich_as: str = ""
    base: str = ""  # folder of the profiles file: the cache and its pins stay with it

    @property
    def db_path(self):
        return os.path.join(self.base, ".cache", self.name, "prune.db")

    @property
    def out_dir(self):
        return os.path.join("out", self.name)

    @property
    def key_label(self):
        # A key can be a valid variable name, so only a conventional one is repeated.
        if _PRINTABLE_VARIABLE.fullmatch(self.key_env):
            return self.key_env
        return f"the variable named by key_env in [{self.name}]"

    def key(self):
        value = os.environ.get(self.key_env, "").strip()
        immich.check_printable(self.key_label, value)
        return value


def _url(name, value):
    bad = ValueError(f"[{name}] immich_url must be a plain http(s) address such as http://immich.local:2283, "
                     "without a user name, password, query or fragment")
    if "@" in value or "?" in value or "#" in value or not all("!" <= c <= "~" for c in value):
        raise bad
    try:
        u = urllib.parse.urlsplit(value)
        u.port
    except ValueError:
        raise bad from None
    if u.scheme.lower() not in ("http", "https") or not u.hostname:
        raise bad
    return value.rstrip("/")


def load(path=FILE):
    """{name: Profile} in file order."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with open(path, encoding="utf-8") as fh:
            parser.read_file(fh)
    except FileNotFoundError:
        raise ValueError(f"no profiles file at {path}; create {FILE} here or pass --profiles PATH") from None
    except configparser.Error as e:
        # configparser quotes the offending line, which may hold a key.
        line = getattr(e, "lineno", None) or next((n for n, _ in getattr(e, "errors", [])), None)
        where = f" near line {line}" if line else ""
        raise ValueError(f"{path} is not a valid profiles file{where}: check for a repeated section or field, "
                         "or a line that is not `field = value`") from None
    if parser.defaults():
        raise ValueError(f"{path}: a [DEFAULT] section is not allowed; give every profile its own fields")

    out, names, googles, servers = {}, set(), {}, {}
    for name in parser.sections():
        if not _NAME.fullmatch(name):
            raise ValueError(f"{path}: a profile name may only use letters, digits, - and _ (at most 32), "
                             "starting with a letter or digit")
        if name.casefold() in names:
            raise ValueError(f"{path}: two profile names differ only in case: {name}")
        names.add(name.casefold())
        fields = dict(parser.items(name))
        if set(fields) - set(REQUIRED) - set(OPTIONAL):
            raise ValueError(f"[{name}] has an unknown field; allowed: {', '.join(REQUIRED + OPTIONAL)}")
        for f in REQUIRED:
            if not fields.get(f):
                raise ValueError(f"[{name}] is missing {f}")
        google, var = fields["google"], fields["key_env"]
        if any(c.isspace() for c in google):
            raise ValueError(f"[{name}] google must be one account address")
        if not _VARIABLE.fullmatch(var):
            raise ValueError(f"[{name}] key_env must be the NAME of an environment variable, never the key itself")
        if google.casefold() in googles:
            raise ValueError(f"[{name}] and [{googles[google.casefold()]}] have the same google account")
        googles[google.casefold()] = name
        url = _url(name, fields["immich_url"])
        first = servers.setdefault(var.casefold(), (immich.normalise_url(url), name))
        if first[0] != immich.normalise_url(url):
            raise ValueError(f"[{name}] and [{first[1]}] share a key_env but not a server; "
                             "a key would be sent to the other profile's server")
        accept = tuple(dict.fromkeys(x.strip() for x in fields.get("accept_from", "").split(",") if x.strip()))
        out[name] = Profile(name, google, url, var, accept, fields.get("same_immich_as", ""),
                            os.path.dirname(path))

    if not out:
        raise ValueError(f"{path} has no profiles")
    for p in out.values():
        for other in p.accept_from:
            if other == p.name:
                raise ValueError(f"[{p.name}] accept_from names itself")
            if other not in out:
                shown = f" {other}" if _NAME.fullmatch(other) else ""
                raise ValueError(f"[{p.name}] accept_from names an unknown profile{shown}; "
                                 f"use a comma-separated list of: {', '.join(out)}")
        same = p.same_immich_as
        if same:
            if same == p.name or same not in out:
                raise ValueError(f"[{p.name}] same_immich_as must name one other profile of: {', '.join(out)}")
            if immich.normalise_url(out[same].immich_url) != immich.normalise_url(p.immich_url):
                raise ValueError(f"[{p.name}] same_immich_as names [{same}], which has another immich_url; "
                                 "one Immich account is on one server, so write the same address in both")
    return out


def get(all_profiles, name):
    if name not in all_profiles:
        raise ValueError(f"no such profile; the file has: {', '.join(all_profiles)}")
    return all_profiles[name]


def others(all_profiles, prof):
    """[(Profile, accepted)]: accepted ones in accept_from order, then the rest in file order."""
    rest = [p for n, p in all_profiles.items() if n != prof.name and n not in prof.accept_from]
    return [(all_profiles[n], True) for n in prof.accept_from] + [(p, False) for p in rest]


class CacheError(immich.ImmichError):
    pass


def cached(prof, key):
    """A meta value of the profile's cache, without creating one."""
    if not os.path.exists(prof.db_path):
        return None
    try:
        db = store.connect(prof.db_path)
        try:
            return store.get_meta(db, key)
        finally:
            db.close()
    except (sqlite3.Error, OSError) as e:
        raise CacheError(f"the cache of profile {prof.name} can't be read: {e}") from None


def resolve_user(prof, ask, failed=None):
    """(id, name) of the Immich user the profile's key has now, or None if it can't be told."""
    try:
        key = prof.key()
        return ask(prof.immich_url, key) if key else None
    except (immich.ImmichError, ValueError, OSError) as e:
        if failed:
            failed(e)
        return None


def cached_user(prof):
    """(id, name) of the user the profile's cache is bound to, or None."""
    user_id = cached(prof, "immich_user_id")
    return (user_id, cached(prof, "immich_user_name")) if user_id else None


def check_google(prof, bound):
    if bound and bound.casefold() != prof.google.casefold():
        raise ValueError(f"the cache of profile {prof.name} belongs to Google account {bound}, but the profiles "
                         "file now names another; restore it, or use a new profile name")


def bind_google(db, prof):
    """Called once an export of the profile's account was accepted, so a typo alone is never locked in."""
    db.execute("INSERT OR IGNORE INTO meta VALUES ('google_account', ?)", (prof.google,))
    db.commit()
    check_google(prof, store.get_meta(db, "google_account"))


def declared_same(prof, everyone):
    """Names of the profiles that `same_immich_as` links to `prof`, in either direction and through others."""
    names = {prof.name}
    while True:
        more = set()
        for p in everyone.values():
            if p.same_immich_as and (p.name in names or p.same_immich_as in names):
                more |= {p.name, p.same_immich_as}
        if more <= names:
            return names
        names |= more


def check_shared_user(prof, user, everyone, seen, needed, note):
    """Hold the profiles' Immich users against what `same_immich_as` declares: linked ones are one user, others not.

    `user` is (id, name) of `prof`; `seen` holds the users of keys read in this run, and the caches add what
    earlier runs bound. The server is left out on purpose: one server can be reached by two addresses.

    A cache that can't be read is an error for a profile the run accepts (`needed`) or one linked to `prof`, and
    for any other while `prof` is unbound and that profile's key told nothing: the cache is then the only way to
    catch a wrong key. Otherwise it only gets a `note`.
    """
    if not user or not user[0]:
        return
    same = declared_same(prof, everyone)

    def who(u):
        return f"{u[1] or '(unnamed)'} (user {u[0]})"

    for other in everyone.values():
        if other.name == prof.name:
            continue
        try:
            bound = cached_user(other)
        except CacheError as e:
            if other.name in needed or other.name in same or not (seen.get(other.name) or cached_user(prof)):
                raise
            note(f"{prof.name} couldn't be compared with {other.name}: {e}")
            bound = None
        for theirs in filter(None, (seen.get(other.name), bound)):
            keys = f"{prof.key_label} or {other.key_label}"
            if other.name in same and theirs[0] != user[0]:
                raise immich.ImmichError(
                    f"same_immich_as says profiles {prof.name} and {other.name} are one Immich user, but "
                    f"{prof.name} is {who(user)} and {other.name} is {who(theirs)}. Remove the line, or fix a wrong "
                    f"key ({keys}), then run `profiles check`")
            if other.name not in same and theirs[0] == user[0]:
                raise immich.ImmichError(
                    f"profiles {prof.name} and {other.name} are the same Immich user. If a key is wrong, fix "
                    f"{keys}, then run `profiles check`. If they are one person with two Google accounts, "
                    f"add `same_immich_as = {other.name}` to [{prof.name}]")


def check(prof, everyone, seen, ask):
    """(report lines, usable) for `profiles check`. Read-only."""
    lines, usable = [f"[{prof.name}]"], True

    def fail(text):
        nonlocal usable
        usable = False
        lines.append(f"  {text}")

    def note(text):
        if f"  note: {text}" not in lines:
            lines.append(f"  note: {text}")

    own, index = None, "index: not built yet"
    try:
        own = cached_user(prof)
        if os.path.exists(prof.db_path):
            age = immich.index_age_hours(cached(prof, "immich_indexed_at"))
            index = "index: no complete refresh yet" if age is None else f"index: {age:.1f} h old"
        check_google(prof, cached(prof, "google_account"))
    except CacheError as e:
        index = "index: unreadable"
        fail(f"error: {e}")
    except ValueError as e:
        fail(f"error: {e}")
    bound = own[0] if own else None
    for user in (seen.get(prof.name), own):
        try:
            check_shared_user(prof, user, everyone, seen, set(prof.accept_from), note)
        except immich.ImmichError as e:
            fail(f"error: {e}")
            break

    try:
        key = prof.key()
        if not key:
            fail(f"key: {prof.key_label} is not set")
        else:
            lines.append(f"  key: {prof.key_label} is set")
            have = immich.key_permissions(prof.immich_url, key)
            everything = "all" in have
            missing = [] if everything else [p for p in NEEDED if p not in have]
            if missing:
                fail(f"missing permissions: {', '.join(missing)}")
            albums = [] if everything else [p for p in ALBUMS if p not in have]
            if albums:
                lines.append(f"  for `albums` also missing: {', '.join(albums)}")
            unneeded = sorted(set(have) - set(NEEDED) - set(ALBUMS))
            if unneeded:
                lines.append(f"  unneeded permissions: {', '.join(unneeded)}")
            if "user.read" not in missing:
                user_id, user_name = ask(prof.immich_url, key)
                lines.append(f"  Immich user: {user_name or '(unnamed)'}")
                if bound and bound != user_id:
                    fail(immich.pinned_message(own[1] or bound, prof.db_path))
    except (immich.ImmichError, ValueError, OSError) as e:
        fail(f"error: {e}")
    lines.append(f"  {index}")
    lines.append(f"  status: {'ok' if usable else 'UNUSABLE'}")
    return lines, usable
