"""Shared paths, constants and helpers for the NBA props bot."""
from __future__ import annotations

import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DOCS = ROOT / "docs"
TMP = ROOT / ".tmp"
for _d in (DATA, DOCS, TMP):
    _d.mkdir(exist_ok=True)

BOX_CSV = DATA / "boxscores.csv"          # current-season box scores (committed)
HISTORY_CSV = DATA / "history.csv"        # every pick + its graded result (committed)
LINES_JSON = TMP / "lines.json"           # today's PrizePicks + sportsbook lines
SLATE_JSON = TMP / "slate.json"           # today's games from ESPN
INJURIES_JSON = TMP / "injuries.json"     # today's injury report
PICKS_JSON = TMP / "picks.json"           # ranked picks for today
STATUS_JSON = TMP / "status.json"         # per-step status, shown as warnings on the dashboard

ET = ZoneInfo("America/New_York")

# PrizePicks breakeven win rate per pick.
BREAKEVEN_POWER2 = 0.5774   # 2-pick Power pays 3x -> 1/sqrt(3)
BREAKEVEN_FLEX = 0.542      # 5/6-pick Flex, standard payouts

# Odds API market key -> list of box-score columns that are summed.
MARKETS = {
    "player_points": ["pts"],
    "player_rebounds": ["reb"],
    "player_assists": ["ast"],
    "player_threes": ["fg3m"],
    "player_blocks": ["blk"],
    "player_steals": ["stl"],
    "player_turnovers": ["tov"],
    "player_points_rebounds_assists": ["pts", "reb", "ast"],
    "player_points_rebounds": ["pts", "reb"],
    "player_points_assists": ["pts", "ast"],
    "player_rebounds_assists": ["reb", "ast"],
    "player_blocks_steals": ["blk", "stl"],
}
STAT_LABEL = {
    "player_points": "Points", "player_rebounds": "Rebounds", "player_assists": "Assists",
    "player_threes": "3-PT Made", "player_blocks": "Blocks", "player_steals": "Steals",
    "player_turnovers": "Turnovers", "player_points_rebounds_assists": "Pts+Rebs+Asts",
    "player_points_rebounds": "Pts+Rebs", "player_points_assists": "Pts+Asts",
    "player_rebounds_assists": "Rebs+Asts", "player_blocks_steals": "Blks+Stls",
}

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
UA = {"Accept": "application/json"}  # note: a User-Agent containing "bot" gets 403 from ESPN


def load_env() -> None:
    """Load KEY=VALUE pairs from .env into os.environ (no extra dependency)."""
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def get_json(url: str, params: dict | None = None, tries: int = 3, timeout: int = 20):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            if r.status_code == 200:
                return r
            last = RuntimeError(f"HTTP {r.status_code} from {url}: {r.text[:200]}")
            if r.status_code in (401, 403, 404, 422):
                break
        except requests.RequestException as e:
            last = e
        time.sleep(1.5 * (i + 1))
    raise last  # type: ignore[misc]


def norm_name(name: str) -> str:
    """Normalize player names so ESPN and sportsbook spellings match."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'`\-]", " ", s)
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def today_et() -> datetime:
    return datetime.now(ET)


def et_date_str(dt: datetime | None = None) -> str:
    return (dt or today_et()).strftime("%Y-%m-%d")


def utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def update_status(step: str, ok: bool, message: str = "") -> None:
    import json
    st = json.loads(STATUS_JSON.read_text()) if STATUS_JSON.exists() else {}
    st[step] = {"ok": ok, "message": message, "at": utc_iso(datetime.now(timezone.utc))}
    STATUS_JSON.write_text(json.dumps(st, indent=2))


def daterange(start: datetime, end: datetime):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)
