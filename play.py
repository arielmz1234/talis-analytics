"""Google Play Console bulk-report export (Cloud Storage) -> daily rows.

Play writes monthly CSVs (UTF-16) into the developer's bucket, refreshed daily:
  stats/installs/installs_<pkg>_<YYYYMM>_overview.csv
  stats/store_performance/...<pkg>_<YYYYMM>_...csv   (store listing visitors/acquisitions)
  acquisition/retained_installers/...                 (older accounts; retention)
File names inside the newer folders vary, so we list by prefix and match on pkg + month.
"""
import csv, io, json, os
from collections import defaultdict
from datetime import date

from google.cloud import storage
from google.oauth2 import service_account

PKG = os.environ.get("ANDROID_PACKAGE", "com.tali.notes")


def _months(n=2):
    y, m = date.today().year, date.today().month
    for _ in range(n):
        yield f"{y}{m:02d}"
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)


def _read(blob):
    raw = blob.download_as_bytes()
    text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    print(f"Android columns {blob.name}: {list(rows[0].keys()) if rows else 'empty'}")
    for r in rows[-2:]:
        print("   sample:", dict(r))
    return rows


def _find(bucket, prefix, ym):
    """Blobs under prefix for this app+month; the overview file first if there is one."""
    blobs = [b for b in bucket.list_blobs(prefix=prefix) if PKG in b.name and ym in b.name and b.name.endswith(".csv")]
    over = [b for b in blobs if "overview" in b.name]
    return over[:1] or blobs[:1]


def _num(row, *names):
    low = {k.strip().lower(): v for k, v in row.items() if k}
    for n in names:
        v = (low.get(n) or "").replace(",", "").replace("%", "").strip()
        if v:
            try:
                return float(v)
            except ValueError:
                pass
    return 0.0


def fetch():
    creds = service_account.Credentials.from_service_account_info(json.loads(os.environ["GCP_SA_JSON"]))
    bucket = storage.Client(credentials=creds, project=creds.project_id).bucket(os.environ["PLAY_BUCKET"])

    names = [b.name for b in bucket.list_blobs() if PKG in b.name]
    print(f"Android files with {PKG}: {len(names)}")
    for n in sorted(names)[-60:]:
        print("  ", n)
    totals = defaultdict(lambda: defaultdict(float))
    for ym in _months():
        for b in _find(bucket, "stats/installs/", ym):
            for r in _read(b):
                t = totals[r.get("Date", "")]
                t["downloads"] += _num(r, "daily user installs", "install events")
                t["active"] += _num(r, "active device installs", "total user installs")
        for b in _find(bucket, "stats/store_performance/", ym):
            print("Android store performance file:", b.name)
            for r in _read(b):
                t = totals[r.get("Date", "")]
                t["page_views"] += _num(r, "store listing visitors")
        for b in _find(bucket, "acquisition/retained_installers/", ym):
            for r in _read(b):
                t = totals[r.get("Date", "")]
                if not t["page_views"]:
                    t["page_views"] += _num(r, "store listing visitors")
                t["retained_7d"] += _num(r, "installers retained for 7 days")
    totals.pop("", None)
    if not totals:
        print("Android: no files yet. New service accounts can take up to 24h to see the bucket.")
    return totals
