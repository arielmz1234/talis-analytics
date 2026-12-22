"""App Store Connect Analytics Reports API -> daily rows.

Flow (Apple's model): one ONGOING report request per app (created once),
then each day Apple publishes report *instances* with gzipped TSV *segments*.
First data appears 24-48h after the request is created.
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


NUMBERS = {"counts", "count", "unique counts", "sessions", "total session duration", "unique devices"}


def _metric(kind, row):
    """Which of our metrics this line feeds, and its number."""
    if kind == "engagement":
        ev = row.get("Event", "").strip().lower()
        return {"impression": "impressions", "page view": "page_views"}.get(ev), _col(row, "counts", "count")
    if kind == "downloads":  # first-time downloads, not redownloads or updates
        return "downloads" if "first" in row.get("Download Type", "").lower() else None, _col(row, "counts", "count")
    return "active", _col(row, "unique devices")


def fetch():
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

    # Apple sends a day again in later instances, whole or with corrections. So a line of a report is known by
    # its day and all its labels: summed inside one instance, and the largest across instances, never added twice.
    part = {a: defaultdict(lambda: defaultdict(float)) for a in have}
    for access, req_id in have.items():
        for rep in c.get(f"/analyticsReportRequests/{req_id}/reports"):
            kind = REPORTS.get(rep["attributes"]["name"])
            if not kind:
                continue
            insts = c.get(f"/analyticsReports/{rep['id']}/instances", **{"filter[granularity]": "DAILY"})
            best = {}
            for inst in insts[:120]:
                lines = defaultdict(float)
                for seg in c.get(f"/analyticsReportInstances/{inst['id']}/segments"):
                    raw = requests.get(seg["attributes"]["url"], timeout=60).content
                    text = gzip.decompress(raw).decode("utf-8")
                    for row in csv.DictReader(io.StringIO(text), delimiter="\t"):
                        d, (metric, n) = row.get("Date", "").strip(), _metric(kind, row)
                        if d and metric:
                            labels = tuple(v for k, v in row.items() if k and k.strip().lower() not in NUMBERS)
                            lines[(d, metric, labels)] += n
                for key, n in lines.items():
                    best[key] = max(best.get(key, 0), n)
            for (d, metric, _), n in best.items():
                part[access][d][metric] += n
    # The two streams overlap and either can be partial for a day (a report not delivered yet), so
    # per day and metric take the larger of the two, never a missing report's zero.
    totals = defaultdict(dict)
    for src in part.values():
        for d, m in src.items():
            for k, v in m.items():
                totals[d][k] = max(totals[d].get(k, 0), v)
    for d in sorted(totals)[-10:]:
        print(f"iOS {d}: {dict(totals[d])}")
    return totals
