import csv
import hashlib
import json
import os
import random
import time
from collections import Counter, defaultdict

from . import match

GB = 1024 ** 3
FIELDS = ["year", "decision", "reason", "tier", "file_name", "media_key", "dedup_key",
          "size", "takes_up_space", "immich_id", "owner", "note"]


def inventory_hash(records):
    blob = json.dumps(sorted(records, key=lambda r: r.get("mediaKey", "")), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def summary_text(decisions, header=""):
    years = sorted({d.year for d in decisions})
    reasons = sorted({d.reason for d in decisions if d.decision == "keep"})
    cols = ["year", "items", "trash"] + reasons + ["quota_GB", "free_GB"]
    rows = []
    for y in years:
        ds = [d for d in decisions if d.year == y]
        c = Counter(d.reason for d in ds if d.decision == "keep")
        tr = [d for d in ds if d.decision == "trash"]
        q = sum(d.size for d in tr if d.takes_up_space is True) / GB
        f = sum(d.size for d in tr if d.takes_up_space is not True) / GB
        rows.append([str(y or "none"), str(len(ds)), str(len(tr))] + [str(c.get(r, 0)) for r in reasons]
                    + [f"{q:.2f}", f"{f:.2f}"])
    tot = ["total", str(len(decisions)), str(sum(d.decision == "trash" for d in decisions))]
    for i in range(len(reasons)):
        tot.append(str(sum(int(r[3 + i]) for r in rows)))
    tot += [f"{sum(float(r[-2]) for r in rows):.2f}", f"{sum(float(r[-1]) for r in rows):.2f}"]
    rows.append(tot)
    widths = [max(len(cols[i]), *(len(r[i]) for r in rows)) for i in range(len(cols))]
    line = lambda r: "  ".join(v.rjust(w) for v, w in zip(r, widths))
    out = [header] if header else []
    out += [line(cols), line(["-" * w for w in widths])] + [line(r) for r in rows]
    out += ["", "quota_GB = trash that frees Google quota; free_GB = trash of items that do not count toward quota.",
            "Everything not marked trash is KEPT. Review near_miss, degraded and many_to_one rows before widening."]
    borrowed = Counter(d.owner for d in decisions if d.decision == "trash" and d.owner)
    if borrowed:
        per = ", ".join(f"{name}: {n}" for name, n in sorted(borrowed.items()))
        out += ["", f"WARNING: {sum(borrowed.values())} item(s) marked trash rest on a copy in another account ({per}).",
                "You have no good enough copy of your own: once trashed, you depend on theirs."]
    return "\n".join(out) + "\n"


def write_outputs(decisions, outdir, header="", seed=None):
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "report.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for d in decisions:
            row = d.as_dict()
            w.writerow({k: row[k] for k in FIELDS})
    rng = random.Random(seed)
    by_year = defaultdict(list)
    for d in decisions:
        if d.decision == "trash":
            by_year[d.year].append(d)
    with open(os.path.join(outdir, "sample.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for y in sorted(by_year):
            for d in rng.sample(by_year[y], min(25, len(by_year[y]))):
                row = d.as_dict()
                w.writerow({k: row[k] for k in FIELDS})
    text = summary_text(decisions, header)
    with open(os.path.join(outdir, "summary.txt"), "w") as fh:
        fh.write(text)
    return text


def write_plan(decisions, records, account, scope, outdir, owner, exported_at=None):
    rec_by_key = {r.get("mediaKey"): r for r in records}
    items = []
    for d in decisions:
        if d.decision != "trash":
            continue
        r = rec_by_key.get(d.media_key, {})
        items.append({"dedupKey": d.dedup_key, "mediaKey": d.media_key, "fileName": d.file_name,
                      "timestamp": r.get("timestamp"), "year": d.year, "owner": d.owner, "immichId": d.immich_id})
    plan = {
        "version": 1,
        "kind": "trash",
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "createdMs": int(time.time() * 1000),
        "account": account,
        "exportedAt": exported_at,
        "immich": owner,
        "scope": scope,
        "inventoryHash": inventory_hash(records),
        "count": len(items),
        "items": items,
    }
    path = os.path.join(outdir, "plan.json")
    with open(path, "w") as fh:
        json.dump(plan, fh, indent=1)
    return path


def write_missing(missing, account, scope, outdir, owner):
    """Write download-plan.json (key `downloads`, never `items`) and missing.csv; return (path, table)."""
    rows = sorted(missing, key=lambda r: (r.get("timestamp") is None, r.get("timestamp") or 0))
    downloads = [{"mediaKey": r.get("mediaKey"), "dedupKey": r.get("dedupKey"), "fileName": r.get("fileName"),
                  "size": r.get("size"), "timestamp": r.get("timestamp"), "year": match.year_of(r)} for r in rows]
    total = sum(d["size"] or 0 for d in downloads)
    plan = {
        "version": 1,
        "kind": "download",
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "createdMs": int(time.time() * 1000),
        "account": account,
        "immich": owner,
        "scope": scope,
        "count": len(downloads),
        "totalBytes": total,
        "downloads": downloads,
    }
    path = os.path.join(outdir, "download-plan.json")
    with open(path, "w") as fh:
        json.dump(plan, fh, indent=1)

    by_month = defaultdict(lambda: [0, 0])
    by_year = defaultdict(lambda: [0, 0])
    for r in rows:
        lm = match.local_ms(r)
        y = match.year_of(r)
        month = f"{y:04d}-{time.strftime('%m', time.gmtime(lm / 1000))}" if lm is not None else "none"
        for tab, k in ((by_month, (y, month)), (by_year, y)):
            tab[k][0] += 1
            tab[k][1] += r.get("size") or 0
    with open(os.path.join(outdir, "missing.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["year", "month", "items", "bytes"])
        for (y, m), (n, b) in sorted(by_month.items()):
            w.writerow([y, m, n, b])
    lines = [f"{'year':>6}  {'items':>8}  {'GB':>8}"]
    for y, (n, b) in sorted(by_year.items()):
        lines.append(f"{(y or 'none')!s:>6}  {n:>8}  {b / GB:>8.2f}")
    lines.append(f"{'total':>6}  {len(downloads):>8}  {total / GB:>8.2f}")
    return path, "\n".join(lines)
