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


def env_config():
    """(url, key) from the environment. Errors never repeat the values: they can hold secrets."""
    url = os.environ.get("IMMICH_URL", "").strip().rstrip("/")
    key = os.environ.get("IMMICH_API_KEY", "").strip()
    if "@" in url:
        raise ImmichError("IMMICH_URL must not contain a user name or password")
    for name, value in (("IMMICH_URL", url), ("IMMICH_API_KEY", key)):
        if not all(" " <= c <= "~" for c in value):
            raise ImmichError(f"{name} contains control or non-ASCII characters")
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
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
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
            raise ImmichError("bad request or response talking to Immich; check IMMICH_URL and IMMICH_API_KEY") from None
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


def refresh_index(db, log=print):
    """Full re-page of the key user's own assets; every other row is dropped."""
    url, key = _config()
    # Committed up front, so an interrupted refresh leaves an index that is never treated as fresh.
    db.execute("DELETE FROM meta WHERE k='immich_indexed_at'")
    db.commit()
    user_id, user_name = whoami(url, key)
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
        store.set_meta(db, "immich_server", normalise_url(url))
        store.set_meta(db, "immich_user_id", user_id)
        store.set_meta(db, "immich_user_name", user_name)
        store.set_meta(db, "immich_indexed_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return len(kept)
