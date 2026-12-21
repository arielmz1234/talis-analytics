"""Merge both stores into one Google Sheet tab ("daily"), keeping all history (the widget shows all-time totals).

Schema (one row per date x platform), stable so the widget can rely on it:
date | platform | impressions | page_views | downloads | active | retained_7d
"""
import json, os, sys, traceback

import gspread

import apple, play

COLS = ["date", "platform", "impressions", "page_views", "downloads", "active", "retained_7d"]
# Metrics a store's exports do not offer at all: kept blank (shown as "not available"), never 0.
NA = {"android": {"impressions", "retained_7d"}, "ios": {"retained_7d"}}


def main():
    gc = gspread.service_account_from_dict(json.loads(os.environ["GCP_SA_JSON"]))
    sh = gc.open_by_key(os.environ["SHEET_ID"])
    try:
        ws = sh.worksheet("daily")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet("daily", rows=400, cols=len(COLS))

    # existing rows keyed by (date, platform) so a failed store doesn't wipe history
    data = {(r["date"], r["platform"]): r for r in ws.get_all_records() if r.get("date")}

    # Merge per metric: a store's new number replaces the old one, but a report that is missing or
    # still partial (0) never wipes a number we already have.
    failed = []
    for platform, fn in (("ios", apple.fetch), ("android", play.fetch)):
        try:
            for d, m in fn().items():
                old = data.get((d, platform), {})
                row = {"date": d, "platform": platform}
                for k in COLS[2:]:
                    new, prev = m.get(k), old.get(k, "")
                    row[k] = int(new) if new is not None and (new > 0 or prev in ("", None, 0, "0")) else prev
                data[(d, platform)] = row
        except Exception:
            traceback.print_exc()
            failed.append(platform)

    for r in data.values():
        for k in NA.get(r["platform"], ()):
            r[k] = ""
    rows = sorted(data.values(), key=lambda r: (str(r["date"]), r["platform"]))
    if ws.row_count < len(rows) + 1:
        ws.resize(rows=len(rows) + 50)
    ws.clear()
    ws.update([COLS] + [[r.get(c, 0) for c in COLS] for r in rows], "A1")
    print(f"wrote {len(rows)} rows; failed: {failed or 'none'}")
    sys.exit(1 if failed else 0)  # red run in GitHub = you get an email


if __name__ == "__main__":
    main()
