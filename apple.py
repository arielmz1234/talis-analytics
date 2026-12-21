"""App Store Connect Analytics Reports API -> daily rows.

Flow (Apple's model): an ONGOING report request (new days) and a ONE_TIME_SNAPSHOT request
(history) per app, created once; Apple then publishes report *instances* with gzipped TSV
*segments*. Each request's first data appears 24-48h after it is created.
"""
import csv, gzip, io, os, time
from collections import defaultdict

import jwt  # PyJWT[crypto]
import requests

API = "https://api.appstoreconnect.apple.com/v1"
BUNDLE_ID = os.environ.get("IOS_BUNDLE_ID", "com.tali.notes")

# report name -> what we take from it
REPORTS = {
    "App Store Discovery and Engagement Standard": "engagement",
    "App Downloads Standard": "downloads",
    "App Sessions Standard": "sessions",
}


def _token():
    now = int(time.time())
    return jwt.encode(
        {"iss": os.environ["ASC_ISSUER_ID"], "iat": now, "exp": now + 1100, "aud": "appstoreconnect-v1"},
        os.environ["ASC_PRIVATE_KEY"],
        algorithm="ES256",
        headers={"kid": os.environ["ASC_KEY_ID"], "typ": "JWT"},
    )


class Client:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {_token()}"

    def get(self, path, **params):
        url = path if path.startswith("http") else API + path
        out = []
        while url:
            r = self.s.get(url, params=params, timeout=30)
            r.raise_for_status()
            j = r.json()
            out += j["data"] if isinstance(j["data"], list) else [j["data"]]
            url, params = j.get("links", {}).get("next"), None
        return out

    def post(self, path, body):
        r = self.s.post(API + path, json=body, timeout=30)
        r.raise_for_status()
        return r.json()["data"]


def _col(row, *names):
    """Apple's column names vary slightly between reports; match loosely."""
    low = {k.strip().lower(): v for k, v in row.items()}
    for n in names:
        if n in low and low[n] not in ("", None):
            return float(low[n])
    return 0.0


def fetch(days=14):
    c = Client()
    app = c.get("/apps", **{"filter[bundleId]": BUNDLE_ID})[0]
    app_id = app["id"]

    # ONGOING = new days from now on; ONE_TIME_SNAPSHOT = the history before that. Apple builds each in 24-48h.
    reqs = c.get(f"/apps/{app_id}/analyticsReportRequests")
    have = {r["attributes"]["accessType"]: r["id"] for r in reqs}
    for access in ("ONGOING", "ONE_TIME_SNAPSHOT"):
        if access not in have:
            have[access] = c.post("/analyticsReportRequests", {"data": {
                "type": "analyticsReportRequests",
                "attributes": {"accessType": access},
                "relationships": {"app": {"data": {"type": "apps", "id": app_id}}},
            }})["id"]
            print(f"iOS: created {access} report request; Apple needs 24-48h before its data.")

    # Each request is summed on its own; per date, ONGOING wins over the snapshot, so no day counts twice.
    part = {a: defaultdict(lambda: defaultdict(float)) for a in have}
    seen_cols, seen_vals = {}, defaultdict(set)  # diagnostics printed at the end of the run
    for access, req_id in have.items():
        for rep in c.get(f"/analyticsReportRequests/{req_id}/reports"):
            kind = REPORTS.get(rep["attributes"]["name"])
            print(f"iOS report [{access}]: {rep['attributes']['name']} -> {kind or 'skipped'}")
            if not kind:
                continue
            insts = c.get(f"/analyticsReports/{rep['id']}/instances", **{"filter[granularity]": "DAILY"})
            for inst in insts[: days if access == "ONGOING" else 120]:
                for seg in c.get(f"/analyticsReportInstances/{inst['id']}/segments"):
                    raw = requests.get(seg["attributes"]["url"], timeout=60).content
                    text = gzip.decompress(raw).decode("utf-8")
                    rd = csv.DictReader(io.StringIO(text), delimiter="\t")
                    seen_cols.setdefault(kind, rd.fieldnames)
                    for row in rd:
                        for cn in ("Event", "Download Type", "Page Type", "Source Type", "Device"):
                            if cn in row and len(seen_vals[(kind, cn)]) < 12:
                                seen_vals[(kind, cn)].add(row[cn])
                        d = row.get("Date", "").strip()
                        if not d:
                            continue
                        t = part[access][d]
                        if kind == "engagement":
                            ev = row.get("Event", "").strip().lower()
                            n = _col(row, "counts", "count")
                            if ev == "impression":
                                t["impressions"] += n
                            elif ev == "page view":
                                t["page_views"] += n
                        elif kind == "downloads":
                            dtype = row.get("Download Type", "").lower()
                            if "first" in dtype:  # first-time downloads, not redownloads/updates
                                t["downloads"] += _col(row, "counts", "count")
                        elif kind == "sessions":
                            t["active"] += _col(row, "unique devices")
    for k, cols in seen_cols.items():
        print(f"iOS columns [{k}]: {cols}")
    for (k, c), vals in seen_vals.items():
        print(f"iOS values [{k}] {c}: {sorted(vals)}")
    totals = dict(part.get("ONE_TIME_SNAPSHOT", {}))
    totals.update(part.get("ONGOING", {}))
    return totals
