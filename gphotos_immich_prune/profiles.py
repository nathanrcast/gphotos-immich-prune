"""profiles.ini: one Google account tied to one Immich account, its key variable, cache and output folder.

Errors never repeat a value that could be a pasted API key.
"""
import configparser
import os
import re
import urllib.parse
from dataclasses import dataclass

from . import immich, store

FILE = "profiles.ini"
REQUIRED = ("google", "immich_url", "key_env")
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

    @property
    def db_path(self):
        return os.path.join(".cache", self.name, "prune.db")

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
        if set(fields) - set(REQUIRED) - {"accept_from"}:
            raise ValueError(f"[{name}] has an unknown field; allowed: {', '.join(REQUIRED)}, accept_from")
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
        out[name] = Profile(name, google, url, var, accept)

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
    return out


def get(all_profiles, name):
    if name not in all_profiles:
        raise ValueError(f"no such profile; the file has: {', '.join(all_profiles)}")
    return all_profiles[name]


def others(all_profiles, prof):
    """[(Profile, accepted)]: accepted ones in accept_from order, then the rest in file order."""
    rest = [p for n, p in all_profiles.items() if n != prof.name and n not in prof.accept_from]
    return [(all_profiles[n], True) for n in prof.accept_from] + [(p, False) for p in rest]


def check(prof):
    """(report lines, usable) for `profiles check`. Read-only."""
    lines, usable = [f"[{prof.name}]"], True

    def fail(text):
        nonlocal usable
        usable = False
        lines.append(f"  {text}")

    bound = None
    if os.path.exists(prof.db_path):
        db = store.connect(prof.db_path)
        bound = store.get_meta(db, "immich_user_id")
        age = immich.index_age_hours(store.get_meta(db, "immich_indexed_at"))
        db.close()
        index = "index: no complete refresh yet" if age is None else f"index: {age:.1f} h old"
    else:
        index = "index: not built yet"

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
                user_id, user_name = immich.whoami(prof.immich_url, key)
                lines.append(f"  Immich user: {user_name or '(unnamed)'}")
                if bound and bound != user_id:
                    fail("this key belongs to another Immich user than the profile's index")
    except (immich.ImmichError, ValueError) as e:
        fail(f"error: {e}")
    lines.append(f"  {index}")
    lines.append(f"  status: {'ok' if usable else 'UNUSABLE'}")
    return lines, usable
