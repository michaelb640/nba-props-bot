"""Log today's top picks to data/history.csv and write the dashboard data files.

Writes docs/picks.json (today) and docs/history.json (track record).
Usage: python tools/build_dashboard.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from common import (BREAKEVEN_FLEX, BREAKEVEN_POWER2, DOCS, HISTORY_CSV, PICKS_JSON, SLATE_JSON,  # noqa: E402
                    STATUS_JSON, et_date_str, utc_iso)
from grade_picks import HIST_COLS, load_history  # noqa: E402

WIN_UNITS = 1 / BREAKEVEN_FLEX - 1  # flex-equivalent payout per winning leg


def log_picks(top: list[dict], date: str) -> pd.DataFrame:
    hist = load_history()
    if not top:  # no lines this run: keep any picks an earlier run logged for this date
        return hist
    # replace today's ungraded rows (a re-run may change them); keep anything already graded
    hist = hist[~((hist["date"] == date) & (hist["outcome"].fillna("") == ""))]
    new = pd.DataFrame([{c: p.get(c) for c in HIST_COLS} for p in top], columns=HIST_COLS)
    new["outcome"] = ""
    hist = pd.concat([hist, new], ignore_index=True) if len(new) else hist
    hist.to_csv(HISTORY_CSV, index=False)
    return hist


def summarize(hist: pd.DataFrame) -> dict:
    g = hist[hist["outcome"].isin(["hit", "miss"])].copy()
    if g.empty:
        return {"graded": 0}
    g["win"] = (g["outcome"] == "hit").astype(int)
    g["units"] = g["win"] * WIN_UNITS - (1 - g["win"])
    daily = g.groupby("date").agg(hits=("win", "sum"), n=("win", "size"), units=("units", "sum")).reset_index()
    daily["cum_units"] = daily["units"].cumsum()
    def table(col, bins=None):
        x = g.copy()
        if bins:
            x[col] = pd.cut(x["prob"], bins, right=False).astype(str)
        t = x.groupby(col).agg(n=("win", "size"), hit=("win", "mean"), pred=("prob", "mean")).reset_index()
        return t.rename(columns={col: "group"}).round(3).to_dict("records")
    return {
        "graded": int(len(g)), "hits": int(g["win"].sum()), "hit_rate": round(float(g["win"].mean()), 4),
        "avg_pred": round(float(g["prob"].mean()), 4), "units": round(float(g["units"].sum()), 2),
        "pushes": int((hist["outcome"] == "push").sum()), "voids": int((hist["outcome"] == "void").sum()),
        "daily": daily.round(3).to_dict("records"),
        "by_stat": table("stat"), "by_side": table("side"),
        "by_conf": table("conf", [0.5, 0.58, 0.62, 0.66, 1.0]),
    }


def main() -> None:
    date = et_date_str()
    picks = json.loads(PICKS_JSON.read_text()) if PICKS_JSON.exists() else {"date": date, "top": [], "slips": {}}
    slate = json.loads(SLATE_JSON.read_text()) if SLATE_JSON.exists() else {"games": []}
    status = json.loads(STATUS_JSON.read_text()) if STATUS_JSON.exists() else {}
    if picks.get("date"):  # log under the slate's date (a late-night run may target tomorrow's slate)
        hist = log_picks(picks["top"], picks["date"])
    else:
        hist = load_history()
    recent = hist.sort_values("date", ascending=False).head(60).fillna("").to_dict("records")
    (DOCS / "picks.json").write_text(json.dumps({
        "date": date, "updated": utc_iso(datetime.now(timezone.utc)),
        "games": slate.get("games", []), "top": picks.get("top", []), "slips": picks.get("slips", {}),
        "scored": len(picks.get("all", [])), "status": status,
        "breakeven": {"flex": BREAKEVEN_FLEX, "power2": BREAKEVEN_POWER2},
    }, indent=1))
    (DOCS / "history.json").write_text(json.dumps({"summary": summarize(hist), "recent": recent}, indent=1, default=str))
    print(f"dashboard written: {len(picks.get('top', []))} picks, {len(hist)} history rows")


if __name__ == "__main__":
    main()
