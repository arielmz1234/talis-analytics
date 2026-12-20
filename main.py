"""Merge both stores into one Google Sheet tab ("daily"), keeping 90 days.

Schema (one row per date x platform), stable so the widget can rely on it:
date | platform | impressions | page_views | downloads | active | retained_7d
"""
import json, os, sys, traceback
from datetime import date, timedelta

import gspread

import apple, play

COLS = ["date", "platform", "impressions", "page_views", "downloads", "active", "retained_7d"]
KEEP_DAYS = 90


def main():
    gc = gspread.service_account_from_dict(json.loads(os.environ["GCP_SA_JSON"]))
    sh = gc.open_by_key(os.environ["SHEET_ID"])
    try:
        ws = sh.worksheet("daily")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet("daily", rows=400, cols=len(COLS))

    # existing rows keyed by (date, platform) so a failed store doesn't wipe history
    data = {(r["date"], r["platform"]): r for r in ws.get_all_records() if r.get("date")}

    failed = []
    for platform, fn in (("ios", apple.fetch), ("android", play.fetch)):
        try:
            for d, m in fn().items():
                data[(d, platform)] = {"date": d, "platform": platform, **{k: int(m.get(k, 0)) for k in COLS[2:]}}
        except Exception:
            traceback.print_exc()
            failed.append(platform)

    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    rows = sorted((r for r in data.values() if str(r["date"]) >= cutoff), key=lambda r: (str(r["date"]), r["platform"]))
    ws.clear()
    ws.update([COLS] + [[r.get(c, 0) for c in COLS] for r in rows], "A1")
    print(f"wrote {len(rows)} rows; failed: {failed or 'none'}")
    sys.exit(1 if failed else 0)  # red run in GitHub = you get an email


if __name__ == "__main__":
    main()
