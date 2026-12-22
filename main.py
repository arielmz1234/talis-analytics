"""Merge both stores into one Google Sheet tab ("daily"), keeping all history (the widget shows all-time totals).

Schema (one row per date x platform), stable so the widget can rely on it:
date | platform | impressions | page_views | downloads | active | retained_7d | then the Android-only extras.
New columns go at the end; the widget finds columns by name.
"""
import json, os, sys, traceback

import gspread

import apple, play

COLS = ["date", "platform", "impressions", "page_views", "downloads", "active", "retained_7d",
        "user_uninstalls", "device_installs", "device_uninstalls", "device_upgrades", "install_events",
        "update_events", "uninstall_events", "store_acquisitions", "crashes", "anrs", "rating_day", "rating_total",
        "acquired_devices", "first_opens", "daily_active"]  # last 3, impressions, retained_7d: Android from Play Console
AVERAGES = {"rating_day", "rating_total"}  # the newest value wins; counts keep the larger one


def main():
    gc = gspread.service_account_from_dict(json.loads(os.environ["GCP_SA_JSON"]))
    sh = gc.open_by_key(os.environ["SHEET_ID"])
    try:
        ws = sh.worksheet("daily")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet("daily", rows=400, cols=len(COLS))

    # existing rows keyed by (date, platform) so a failed store doesn't wipe history
    data = {(r["date"], r["platform"]): r for r in ws.get_all_records() if r.get("date")}

    # Merge per metric, keeping the larger number: a report that is missing or still partial never
    # lowers a day, and a day corrected by hand from the store dashboard keeps its correction.
    failed = []
    for platform, fn in (("ios", apple.fetch), ("android", play.fetch)):
        try:
            for d, m in fn().items():
                old = data.get((d, platform), {})
                row = {"date": d, "platform": platform}
                for k in COLS[2:]:
                    vals = [float(v) for v in (m.get(k), old.get(k)) if v not in ("", None)]
                    row[k] = "" if not vals else round(vals[0], 2) if k in AVERAGES else int(max(vals))
                data[(d, platform)] = row
        except Exception:
            traceback.print_exc()
            failed.append(platform)

    rows = sorted(data.values(), key=lambda r: (str(r["date"]), r["platform"]))
    if ws.row_count < len(rows) + 1:
        ws.resize(rows=len(rows) + 50)
    if ws.col_count < len(COLS):
        ws.resize(cols=len(COLS))
    ws.clear()
    ws.update([COLS] + [[r.get(c, "") for c in COLS] for r in rows], "A1")
    print(f"wrote {len(rows)} rows; failed: {failed or 'none'}")
    sys.exit(1 if failed else 0)  # red run in GitHub = you get an email


if __name__ == "__main__":
    main()
