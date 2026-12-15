"""Fetch NBA box scores from ESPN's public JSON API into a CSV (incremental).

Usage:
  python tools/fetch_stats.py                      # current season -> data/boxscores.csv
  python tools/fetch_stats.py --start 2025-10-21 --end 2026-04-12 --out .tmp/box_2025_26.csv
"""
from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pandas as pd

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from common import BOX_CSV, ESPN, ET, daterange, get_json, today_et, update_status  # noqa: E402

COLS = ["date", "game_id", "team", "opp", "home", "player_id", "player", "pos", "starter",
        "min", "pts", "reb", "ast", "fg3m", "fg3a", "fga", "fta", "stl", "blk", "tov"]
CURRENT_SEASON_START = "2026-10-20"


def scoreboard_games(day: datetime) -> list[dict]:
    d = get_json(f"{ESPN}/scoreboard", {"dates": day.strftime("%Y%m%d"), "limit": 50}).json()
    out = []
    for e in d.get("events", []):
        if e.get("season", {}).get("type") not in (2, 3):      # regular season / playoffs only
            continue
        if e["status"]["type"]["name"] != "STATUS_FINAL":
            continue
        out.append({"game_id": e["id"], "date": day.strftime("%Y-%m-%d")})
    return out


def _split(v: str) -> tuple[int, int]:
    try:
        a, b = v.split("-")
        return int(a), int(b)
    except Exception:
        return 0, 0


def parse_box(game_id: str, date: str) -> list[dict]:
    d = get_json(f"{ESPN}/summary", {"event": game_id}).json()
    comp = d["header"]["competitions"][0]
    side = {c["team"]["abbreviation"]: c["homeAway"] for c in comp["competitors"]}
    teams = list(side)
    rows = []
    for tb in d.get("boxscore", {}).get("players", []):
        team = tb["team"]["abbreviation"]
        opp = [t for t in teams if t != team][0]
        st = tb["statistics"][0]
        keys = st["keys"]
        for a in st["athletes"]:
            stats = a.get("stats") or []
            if a.get("didNotPlay") or not stats:
                continue
            s = dict(zip(keys, stats))
            try:
                mins = float(s.get("minutes", "0") or 0)
            except ValueError:
                mins = 0.0
            if mins <= 0:
                continue
            fg3m, fg3a = _split(s.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "0-0"))
            _, fga = _split(s.get("fieldGoalsMade-fieldGoalsAttempted", "0-0"))
            _, fta = _split(s.get("freeThrowsMade-freeThrowsAttempted", "0-0"))
            num = lambda k: int(float(s.get(k, 0) or 0))  # noqa: E731
            rows.append({
                "date": date, "game_id": game_id, "team": team, "opp": opp,
                "home": int(side[team] == "home"), "player_id": a["athlete"]["id"],
                "player": a["athlete"]["displayName"],
                "pos": (a["athlete"].get("position") or {}).get("abbreviation", ""),
                "starter": int(bool(a.get("starter"))), "min": mins,
                "pts": num("points"), "reb": num("rebounds"), "ast": num("assists"),
                "fg3m": fg3m, "fg3a": fg3a, "fga": fga, "fta": fta,
                "stl": num("steals"), "blk": num("blocks"), "tov": num("turnovers"),
            })
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=CURRENT_SEASON_START)
    ap.add_argument("--end", default=None, help="last date to fetch (default: yesterday ET)")
    ap.add_argument("--out", default=str(BOX_CSV))
    args = ap.parse_args()

    out = __import__("pathlib").Path(args.out)
    existing = pd.read_csv(out, dtype={"game_id": str, "player_id": str}) if out.exists() else pd.DataFrame(columns=COLS)
    have = set(existing["game_id"].astype(str))
    start = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=ET)
    end = (datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=ET) if args.end
           else today_et() - timedelta(days=1))
    if len(existing):  # only re-scan the last few days we already have
        start = max(start, datetime.strptime(existing["date"].max(), "%Y-%m-%d").replace(tzinfo=ET) - timedelta(days=2))

    days = list(daterange(start, end))
    with ThreadPoolExecutor(4) as ex:
        games = [g for gs in ex.map(scoreboard_games, days) for g in gs if g["game_id"] not in have]
    print(f"{len(days)} days scanned, {len(games)} new games")

    new_rows, failed = [], []
    def work(g):
        try:
            return parse_box(g["game_id"], g["date"])
        except Exception as e:  # keep going; report at the end
            failed.append((g["game_id"], str(e)[:120]))
            return []
    with ThreadPoolExecutor(4) as ex:
        for rows in ex.map(work, games):
            new_rows.extend(rows)

    df = pd.concat([existing, pd.DataFrame(new_rows, columns=COLS)], ignore_index=True)
    df = df.drop_duplicates(["game_id", "player_id"]).sort_values(["date", "game_id"])
    df.to_csv(out, index=False)
    msg = f"{len(games)} new games, {len(df)} player-games total" + (f", {len(failed)} failed" if failed else "")
    print(msg)
    for f in failed[:10]:
        print("  failed:", f)
    if out.resolve() == BOX_CSV.resolve():
        update_status("stats", not failed, msg)


if __name__ == "__main__":
    main()
