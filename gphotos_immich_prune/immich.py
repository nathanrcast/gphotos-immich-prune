import http.client
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from . import store


class ImmichError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib resends x-api-key to wherever a redirect points, even another host."""

    def redirect_request(self, *args):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def check_printable(name, value):
    if not all(" " <= c <= "~" for c in value):
        raise ImmichError(f"{name} contains control or non-ASCII characters")


def env_config():
    """(url, key) from the environment. Errors never repeat the values: they can hold secrets."""
    url = os.environ.get("IMMICH_URL", "").strip().rstrip("/")
    key = os.environ.get("IMMICH_API_KEY", "").strip()
    if "@" in url:
        raise ImmichError("IMMICH_URL must not contain a user name or password")
    check_printable("IMMICH_URL", url)
    check_printable("IMMICH_API_KEY", key)
    return url, key


def _config():
    url, key = env_config()
    if not url or not key:
        raise ImmichError("set IMMICH_URL and IMMICH_API_KEY in the environment")
    return url, key


def _post(url, key, body, retries=3):
    return _request("POST", url, key, body, retries)


def _request(method, url, key, body=None, retries=3, perm="asset.read"):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"x-api-key": key, "Content-Type": "application/json", "Accept": "application/json"},
    )
    for attempt in range(retries):
        try:
            with _OPENER.open(req, timeout=60) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                # The Location is not repeated: it can carry credentials.
                raise ImmichError(f"Immich answered with a redirect (HTTP {e.code}), which is not followed because it "
                                  "would send the API key on; set the Immich URL to the final address") from None
            if e.code in (401, 403):
                raise ImmichError(f"Immich rejected the API key (HTTP {e.code}); it needs {perm}")
            if e.code >= 500 and attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise ImmichError(f"Immich HTTP {e.code} from {url}")
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise ImmichError(f"cannot reach Immich: {e.reason}")
        except (ValueError, http.client.HTTPException):
            # Their messages can quote a header value, which is the key.
            raise ImmichError("bad request or response talking to Immich; check the Immich URL and API key") from None
    raise ImmichError("unreachable")


def normalise_url(url):
    """Comparable server identity: no userinfo, default port or trailing slash."""
    u = urllib.parse.urlsplit(url.strip())
    scheme, host = u.scheme.lower(), u.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    if u.port and u.port != {"http": 80, "https": 443}.get(scheme):
        host = f"{host}:{u.port}"
    return f"{scheme}://{host}{u.path.rstrip('/')}"


def whoami(url, key):
    """(id, name) of the key's user."""
    res = _request("GET", f"{url}/api/users/me", key, perm="user.read")
    if not isinstance(res, dict) or not res.get("id") or not isinstance(res["id"], str):
        raise ImmichError("Immich did not say which user this key belongs to")
    return res["id"], res.get("name") or ""


def key_permissions(url, key):
    res = _request("GET", f"{url}/api/api-keys/me", key, perm="a valid key")
    perms = res.get("permissions") if isinstance(res, dict) else None
    if not isinstance(perms, list) or not all(isinstance(p, str) for p in perms):
        raise ImmichError("Immich did not list the key's permissions")
    return perms


PAGE_SIZE = 1000


def iter_pages(url, key, size=PAGE_SIZE):
    """Cursor paging (Immich >= 3.2); falls back to page numbers for older servers."""
    base = {"size": size, "withExif": True, "withDeleted": False}
    body = dict(base, page=1)
    tokens = set()
    while True:
        res = _post(f"{url}/api/search/metadata", key, body)
        assets = res.get("assets") or {}
        items = assets.get("items") or []
        cur, nxt = assets.get("nextCursor"), assets.get("nextPage")
        if not (cur or nxt):
            yield items
            return
        if not items:
            raise ImmichError("Immich returned an empty page with a continuation; paging is not advancing")
        token = ("cursor", cur) if cur else ("page", int(nxt))
        if token in tokens:
            raise ImmichError("Immich repeated a page continuation; paging is not advancing")
        tokens.add(token)
        yield items
        body = dict(base, cursor=cur) if cur else dict(base, page=int(nxt))


def index_age_hours(indexed_at, now=None):
    """Age in hours of an ISO UTC timestamp, or None if missing or unparseable."""
    if not indexed_at:
        return None
    try:
        t = datetime.strptime(indexed_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None
    now = now or datetime.now(timezone.utc)
    return (now - t).total_seconds() / 3600


def index_is_stale(indexed_at, max_age_h, now=None):
    age = index_age_hours(indexed_at, now)
    return age is None or age > max_age_h


def pinned_message(name, path):
    return (f"this key belongs to another Immich user than the profile's index ({name}); fix the key, or use a new "
            f"profile name. If the key is right, this cache was bound by a wrong one: delete {path} "
            "(this also drops its album links and stored decisions)")


def check_pinned(db, user_id):
    """A profile's index stays with the Immich user of its first refresh."""
    bound = store.get_meta(db, "immich_user_id")
    if bound and bound != user_id:
        path = db.execute("PRAGMA database_list").fetchone()[2]
        raise ImmichError(pinned_message(store.get_meta(db, "immich_user_name") or bound, path))


def _invalidate(db):
    # Committed up front, so an interrupted refresh leaves an index that is never treated as fresh.
    db.execute("DELETE FROM meta WHERE k='immich_indexed_at'")
    db.commit()


def refresh_index(db, log=print, config=None, pinned=False):
    """Full re-page of the key user's own assets; every other row is dropped.

    `config` is a profile's (url, key); `pinned` refuses a key of another user and leaves the index as it was.
    """
    url, key = config or _config()
    if not pinned:
        _invalidate(db)
    user_id, user_name = whoami(url, key)
    if pinned:
        check_pinned(db, user_id)
        _invalidate(db)
    seen, kept = set(), set()
    n = 0
    last = 0
    with db:
        for page, items in enumerate(iter_pages(url, key)):
            if items and all(a["id"] in seen for a in items):
                raise ImmichError("Immich returned an already-seen page; paging is not advancing")
            if page == 0 and items and not any(a.get("ownerId") for a in items):
                raise ImmichError("Immich returned assets without ownerId; cannot tell whose they are")
            for a in items:
                seen.add(a["id"])
                if a.get("ownerId") == user_id:
                    store.add_asset(db, a)
                    kept.add(a["id"])
            n += len(items)
            last = len(items)
            log(f"  read {n} Immich assets")
        if len(seen) > len(kept):
            log(f"  skipped {len(seen - kept)} assets not owned by {user_name or user_id} (partner sharing or no owner)")
        if last == PAGE_SIZE:
            log(f"  WARNING: last page was full ({PAGE_SIZE}) with no continuation; "
                "the index may be truncated if Immich changed its paging fields")
        stale = [r[0] for r in db.execute("SELECT id FROM immich") if r[0] not in kept]
        for i in range(0, len(stale), 500):
            chunk = stale[i:i + 500]
            db.execute(f"DELETE FROM immich WHERE id IN ({','.join('?' * len(chunk))})", chunk)
        if pinned:
            check_pinned(db, user_id)  # again: another run may have bound it while this one was reading
        store.set_meta(db, "immich_server", normalise_url(url))
        store.set_meta(db, "immich_user_id", user_id)
        store.set_meta(db, "immich_user_name", user_name)
        store.set_meta(db, "immich_indexed_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return len(kept)
