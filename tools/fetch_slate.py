"""Today's NBA games (ESPN) and injury report (ESPN) -> .tmp/slate.json, .tmp/injuries.json

Usage: python tools/fetch_slate.py [--date YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from common import ESPN, ET, INJURIES_JSON, SLATE_JSON, et_date_str, get_json, update_status  # noqa: E402


def fetch_slate(date: str) -> list[dict]:
    d = get_json(f"{ESPN}/scoreboard", {"dates": date.replace("-", "")}).json()
    games = []
    for e in d.get("events", []):
        if e.get("season", {}).get("type") not in (2, 3):
            continue
        c = e["competitions"][0]
        teams = {x["homeAway"]: x["team"] for x in c["competitors"]}
        start = datetime.strptime(e["date"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=__import__("datetime").timezone.utc)
        games.append({
            "game_id": e["id"],
            "start_utc": e["date"],
            "start_et": start.astimezone(ET).strftime("%-I:%M %p ET"),
            "home": teams["home"]["abbreviation"], "home_name": teams["home"]["displayName"],
            "away": teams["away"]["abbreviation"], "away_name": teams["away"]["displayName"],
            "status": e["status"]["type"]["name"],
        })
    return games


def fetch_injuries() -> list[dict]:
    d = get_json(f"{ESPN}/injuries").json()
    out = []
    for team in d.get("injuries", []):
        for i in team.get("injuries", []):
            a = i.get("athlete", {})
            href = next((l["href"] for l in a.get("links", []) if "/id/" in l.get("href", "")), "")
            m = re.search(r"/id/(\d+)", href)
            out.append({
                "player_id": m.group(1) if m else "",
                "player": a.get("displayName", ""),
                "team": (a.get("team") or {}).get("abbreviation", ""),
                "status": i.get("status", ""),           # Out / Day-To-Day
                "detail": (i.get("details") or {}).get("type", ""),
                "updated": i.get("date", ""),
            })
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=et_date_str())
    args = ap.parse_args()
    try:
        games = fetch_slate(args.date)
        SLATE_JSON.write_text(json.dumps({"date": args.date, "games": games}, indent=2))
        inj = fetch_injuries()
        INJURIES_JSON.write_text(json.dumps(inj, indent=2))
        msg = f"{len(games)} games on {args.date}, {len(inj)} injury entries"
        print(msg)
        update_status("slate", True, msg)
    except Exception as e:
        update_status("slate", False, str(e)[:200])
        raise


if __name__ == "__main__":
    main()
