"""Today's PrizePicks lines + sportsbook prop odds -> .tmp/lines.json

Source: The Odds API (https://the-odds-api.com). PrizePicks is in its "us_dfs" bookmaker set.
Cost: each event call costs (markets returned) x 1 credit, because we name <=10 bookmakers
(= 1 region). Free tier = 500 credits/month, so keep ODDS_MARKETS to ~2 markets.

PrizePicks' own api.prizepicks.com sits behind a captcha bot-check; we do not scrape it.

Fallback with no API key: --lines-file my_lines.csv  (columns: player,market,line)
  market is an Odds API key such as player_points (see common.MARKETS).

Usage: python tools/fetch_lines.py [--date YYYY-MM-DD] [--lines-file path]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from common import (DATA, ET, LINES_JSON, MARKETS, et_date_str, get_json, load_env, norm_name,  # noqa: E402
                    update_status, utc_iso)

API = "https://api.the-odds-api.com/v4/sports/basketball_nba"
DFS_BOOKS = {"prizepicks"}
# 10 bookmakers max = billed as 1 region. Sharp books first.
BOOKS = ["prizepicks", "pinnacle", "draftkings", "fanduel", "betmgm", "williamhill_us",
         "espnbet", "betonlineag", "bovada", "fanatics"]
DEFAULT_MARKETS = "player_points,player_points_rebounds_assists"


def fetch_odds_api(date: str, key: str, markets: list[str]) -> tuple[list[dict], str]:
    day = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=ET)
    # skip games already started (their props are off the board; calling them wastes credits)
    start_from = max(day + timedelta(hours=6), datetime.now(ET))
    params = {"apiKey": key, "commenceTimeFrom": utc_iso(start_from),
              "commenceTimeTo": utc_iso(day + timedelta(hours=30))}
    events = get_json(f"{API}/events", params).json()  # free call
    lines: dict[tuple, dict] = {}
    remaining = None
    for ev in events:
        if remaining is not None and remaining < len(markets):
            print(f"Stopping: only {remaining} credits left")
            break
        r = get_json(f"{API}/events/{ev['id']}/odds", {
            "apiKey": key, "bookmakers": ",".join(BOOKS), "markets": ",".join(markets),
            "oddsFormat": "american"})
        remaining = int(float(r.headers.get("x-requests-remaining", "0") or 0))
        data = r.json()
        for bm in data.get("bookmakers", []):
            for mk in bm.get("markets", []):
                if mk["key"] not in MARKETS:
                    continue
                # group Over/Under outcomes by (player, point)
                pairs: dict[tuple, dict] = defaultdict(dict)
                for o in mk.get("outcomes", []):
                    if o.get("point") is None:
                        continue
                    pairs[(o.get("description", ""), float(o["point"]))][o["name"].lower()] = o.get("price")
                for (player, point), px in pairs.items():
                    k = (norm_name(player), mk["key"])
                    rec = lines.setdefault(k, {"player": player, "player_norm": k[0], "market": mk["key"],
                                               "home": ev["home_team"], "away": ev["away_team"],
                                               "commence": ev["commence_time"], "pp_lines": [], "books": []})
                    if bm["key"] in DFS_BOOKS:
                        rec["pp_lines"].append(point)
                    else:
                        rec["books"].append({"book": bm["key"], "point": point,
                                             "over": px.get("over"), "under": px.get("under")})
    out = [v for v in lines.values() if v["pp_lines"]]
    return out, f"{len(events)} events, {len(out)} PrizePicks props, {remaining} API credits left"


def load_manual(path: str) -> tuple[list[dict], str]:
    out = []
    with open(path) as f:
        for row in csv.DictReader(f):
            mk = row["market"].strip()
            if mk not in MARKETS:
                raise SystemExit(f"Unknown market {mk!r}; use one of {list(MARKETS)}")
            out.append({"player": row["player"].strip(), "player_norm": norm_name(row["player"]),
                        "market": mk, "pp_lines": [float(row["line"])], "books": []})
    return out, f"{len(out)} props from {path} (manual, no sportsbook comparison)"


def main() -> None:
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=et_date_str())
    ap.add_argument("--lines-file")
    args = ap.parse_args()
    key = os.environ.get("ODDS_API_KEY", "").strip()
    markets = [m.strip() for m in os.environ.get("ODDS_MARKETS", DEFAULT_MARKETS).split(",") if m.strip()]
    try:
        if args.lines_file:
            lines, msg = load_manual(args.lines_file)
        elif key:
            lines, msg = fetch_odds_api(args.date, key, markets)
        else:
            raise RuntimeError("No ODDS_API_KEY set and no --lines-file given")
        LINES_JSON.write_text(json.dumps({"date": args.date, "lines": lines}, indent=2))
        if lines and not args.lines_file:  # archive real lines: builds the history the free tier lacks
            arch = DATA / "lines"
            arch.mkdir(exist_ok=True)
            # one file per run (slate date + ET fetch time), so line moves between runs are kept
            stamp = datetime.now(ET).strftime("%Y%m%d-%H%M")
            (arch / f"{args.date}_fetched-{stamp}.json").write_text(json.dumps(lines, separators=(",", ":")))
        print(msg)
        update_status("lines", bool(lines), msg if lines else "No PrizePicks lines found. " + msg)
    except Exception as e:
        LINES_JSON.write_text(json.dumps({"date": args.date, "lines": []}))
        update_status("lines", False, str(e)[:200])
        print("ERROR:", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
