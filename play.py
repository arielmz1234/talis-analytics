"""Google Play Console bulk-report export (Cloud Storage) -> daily rows.

Play writes monthly CSVs (UTF-16) into the developer's bucket, refreshed daily:
  stats/installs/installs_<pkg>_<YYYYMM>_overview.csv
  stats/store_performance/...<pkg>_<YYYYMM>_country.csv   (store listing visitors, all countries)
  stats/ratings/..._overview.csv, stats/crashes/..._overview.csv
Store impressions and day-7 retention are not in these exports (only on Play Console screens).
"""
import csv, io, json, os
from collections import defaultdict
from datetime import date

from google.cloud import storage
from google.oauth2 import service_account

PKG = os.environ.get("ANDROID_PACKAGE", "com.tali.notes")
START = (2026, 10)  # the app's first month on Google Play

# folder -> {our column: names of Google's column}. Counts are summed over a file's rows per day.
COUNTS = {
    "stats/installs/": {
        "downloads": ("daily user installs", "install events"),
        "active": ("active device installs", "total user installs"),
        "user_uninstalls": ("daily user uninstalls",),
        "device_installs": ("daily device installs",),
        "device_uninstalls": ("daily device uninstalls",),
        "device_upgrades": ("daily device upgrades",),
        "install_events": ("install events",),
        "update_events": ("update events",),
        "uninstall_events": ("uninstall events",),
    },
    "stats/store_performance/": {
        "page_views": ("store listing visitors",),
        "store_acquisitions": ("store listing acquisitions",),
    },
    "stats/crashes/": {"crashes": ("daily crashes",), "anrs": ("daily anrs",)},
}
# Averages: taken as they are, never summed.
AVERAGES = {"stats/ratings/": {"rating_day": ("daily average rating",), "rating_total": ("total average rating",)}}


def _months():
    y, m = START
    while (y, m) <= (date.today().year, date.today().month):
        yield f"{y}{m:02d}"
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)


def _read(blob):
    raw = blob.download_as_bytes()
    text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def _find(bucket, prefix, ym):
    """Blobs under prefix for this app+month; the overview file first if there is one."""
    blobs = sorted((b for b in bucket.list_blobs(prefix=prefix) if PKG in b.name and ym in b.name and b.name.endswith(".csv")), key=lambda b: b.name)
    over = [b for b in blobs if "overview" in b.name]
    return over[:1] or blobs[:1]


def _num(row, names):
    """The first of these columns that holds a number; None if there is none ("NA", empty, no column)."""
    low = {k.strip().lower(): v for k, v in row.items() if k}
    for n in names:
        try:
            return float((low.get(n) or "").replace(",", "").replace("%", "").strip())
        except ValueError:
            pass
    return None


def fetch():
    creds = service_account.Credentials.from_service_account_info(json.loads(os.environ["GCP_SA_JSON"]))
    bucket = storage.Client(credentials=creds, project=creds.project_id).bucket(os.environ["PLAY_BUCKET"])

    totals = defaultdict(dict)
    for folder, metrics in {**COUNTS, **AVERAGES}.items():
        for ym in _months():
            for b in _find(bucket, folder, ym):
                rows = _read(b)
                print(f"Android {b.name}: {len(rows)} rows, columns {list(rows[0]) if rows else []}")
                for r in rows:
                    t = totals[r.get("Date", "")]
                    for k, names in metrics.items():
                        v = _num(r, names)
                        if v is not None:
                            t[k] = v if folder in AVERAGES else t.get(k, 0) + v
    totals.pop("", None)
    if not totals:
        print("Android: no files yet. New service accounts can take up to 24h to see the bucket.")
    else:
        sums = {k: sum(m.get(k, 0) for m in totals.values()) for f in COUNTS.values() for k in f}
        print(f"Android {min(totals)} to {max(totals)}: {sums}")
    return totals
