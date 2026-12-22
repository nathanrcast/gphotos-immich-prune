import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import store


class ImmichError(Exception):
    pass


def _config():
    url = os.environ.get("IMMICH_URL", "").rstrip("/")
    key = os.environ.get("IMMICH_API_KEY", "")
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
    raise ImmichError("unreachable")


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
    """Full re-page into the cache; rows no longer returned are dropped."""
    url, key = _config()
    seen = set()
    n = 0
    last = 0
    for items in iter_pages(url, key):
        if items and all(a["id"] in seen for a in items):
            raise ImmichError("Immich returned an already-seen page; paging is not advancing")
        for a in items:
            store.add_asset(db, a)
            seen.add(a["id"])
        n += len(items)
        last = len(items)
        log(f"  indexed {n} Immich assets")
    if last == PAGE_SIZE:
        log(f"  WARNING: last page was full ({PAGE_SIZE}) with no continuation; "
            "the index may be truncated if Immich changed its paging fields")
    stale = [r[0] for r in db.execute("SELECT id FROM immich") if r[0] not in seen]
    for i in range(0, len(stale), 500):
        chunk = stale[i:i + 500]
        db.execute(f"DELETE FROM immich WHERE id IN ({','.join('?' * len(chunk))})", chunk)
    store.set_meta(db, "immich_indexed_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    db.commit()
    return n
