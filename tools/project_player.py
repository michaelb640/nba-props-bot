"""Projection + probability engine (library, used by rank_picks.py and backtest.py).

For a player and stat:
  mean  = per-minute rate (recent-weighted, blended with season) x projected minutes
          x opponent-allowed factor (by position group, shrunk toward 1) x home/away
  dist  = negative binomial with the player's own variance/mean ratio (shrunk to league)
  P(over line) = 1 - CDF(floor(line))   (integer lines can push)
Market signal: de-vig each sportsbook's over/under, back out the mean the market implies,
then evaluate that at the PrizePicks line. Blend market and model.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import optimize, stats

from common import DATA, MARKETS

CALIBRATION_JSON = DATA / "calibration.json"
DEFAULTS = {
    "model_shrink": 0.85,    # pull model probabilities toward 50% (backtest refits this)
    "market_weight": 0.65,   # weight on the sportsbook-implied probability when available
    "pp_line_weight": 0.35,  # no books: weight on the PrizePicks line itself as a ~50/50 market (judgment, not fitted)
    "rate_recent_weight": 0.6,
    "opp_shrink_games": 15,
    "disp_shrink_games": 20,
    "home_factor": 1.01,
    "b2b_minutes": 0.96,
}


def load_params() -> dict:
    p = dict(DEFAULTS)
    if CALIBRATION_JSON.exists():
        p.update({k: v for k, v in json.loads(CALIBRATION_JSON.read_text()).items() if k in DEFAULTS})
    return p


def pos_group(pos: str) -> str:
    pos = (pos or "").upper()
    return "C" if "C" in pos else ("G" if "G" in pos else "F")


def ewm_last(x: np.ndarray, halflife: float) -> float:
    w = 0.5 ** (np.arange(len(x))[::-1] / halflife)
    return float(np.sum(w * x) / np.sum(w))


# ---------- distributions ----------
def dist(mu: float, d: float):
    mu = max(mu, 0.05)
    if d <= 1.02:
        return stats.poisson(mu)
    n = mu / (d - 1)
    return stats.nbinom(n, 1 / d)


def p_over_under(mu: float, d: float, line: float) -> tuple[float, float, float]:
    X = dist(mu, d)
    if float(line).is_integer():
        push = float(X.pmf(int(line)))
        over = float(X.sf(int(line)))
        return over, 1 - over - push, push
    over = float(X.sf(math.floor(line)))
    return over, 1 - over, 0.0


def american_to_prob(price) -> float | None:
    if price is None:
        return None
    price = float(price)
    return 100 / (price + 100) if price > 0 else -price / (-price + 100)


def implied_mean(p_over: float, point: float, d: float) -> float | None:
    """Mean that gives P(X > point) = p_over under the player's dispersion."""
    f = lambda mu: p_over_under(mu, d, point)[0] - p_over  # noqa: E731
    try:
        return optimize.brentq(f, 0.05, max(5.0, point * 4))
    except ValueError:
        return None


# ---------- projector ----------
@dataclass
class Projection:
    mean: float
    disp: float
    minutes: float
    l10: float
    season: float
    games: int
    opp_factor: float
    notes: list[str] = field(default_factory=list)


class Projector:
    """Built from box scores strictly before the target date (no look-ahead)."""

    def __init__(self, box: pd.DataFrame, params: dict | None = None):
        self.p = params or load_params()
        b = box.copy()
        b["pg"] = b["pos"].map(pos_group)
        for mk, cols in MARKETS.items():
            b[mk] = b[cols].sum(axis=1)
        self.box = b.sort_values("date")
        self.by_player = {pid: g for pid, g in self.box.groupby("player_id")}
        self.by_team_game = self.box.groupby(["team", "game_id"])
        self._opp_cache: dict = {}
        self._disp_cache: dict = {}

    # opponent allowed per-minute rate vs league, by position group
    def opp_factor(self, opp: str, pg: str, market: str) -> float:
        key = (opp, pg, market)
        if key not in self._opp_cache:
            b = self.box[self.box["pg"] == pg]
            league = b[market].sum() / max(b["min"].sum(), 1)
            t = b[b["opp"] == opp]
            n = t["game_id"].nunique()
            if n == 0 or league == 0:
                f = 1.0
            else:
                raw = (t[market].sum() / max(t["min"].sum(), 1)) / league
                f = 1 + (raw - 1) * n / (n + self.p["opp_shrink_games"])
            self._opp_cache[key] = float(np.clip(f, 0.8, 1.2))
        return self._opp_cache[key]

    def league_disp(self, market: str) -> float:
        if market not in self._disp_cache:
            vals = []
            for g in self.by_player.values():
                g = g[g["min"] >= 20].tail(30)
                if len(g) >= 10 and g[market].mean() > 0.5:
                    vals.append(g[market].var() / g[market].mean())
            self._disp_cache[market] = float(np.median(vals)) if vals else 1.3
        return self._disp_cache[market]

    def project(self, player_id: str, market: str, opp: str, home: bool, rest_days: int | None,
                missing_teammate_min: float = 0.0) -> Projection | None:
        g = self.by_player.get(str(player_id))
        if g is None or len(g) < 5:
            return None
        g = g.tail(60)
        mins = g["min"].to_numpy(float)
        vals = g[market].to_numpy(float)
        proj_min = ewm_last(mins[-10:], 4)
        notes = []
        if missing_teammate_min > 0:
            # share the missing minutes in proportion to this player's role; capped because
            # the backtest has no historical injury data to validate this adjustment
            extra = min(4.0, missing_teammate_min * proj_min / 240)
            proj_min += extra
            notes.append(f"+{extra:.1f} min (teammates out)")
        if rest_days == 0:
            proj_min *= self.p["b2b_minutes"]
            notes.append("back-to-back")
        proj_min = min(proj_min, 38.0)

        rate_recent = ewm_last(vals / np.maximum(mins, 1), 8)
        rate_season = vals.sum() / max(mins.sum(), 1)
        w = self.p["rate_recent_weight"]
        rate = w * rate_recent + (1 - w) * rate_season
        pg = pos_group(g["pos"].iloc[-1])
        of = self.opp_factor(opp, pg, market)
        mean = rate * proj_min * of * (self.p["home_factor"] if home else 2 - self.p["home_factor"])

        tail = g.tail(30)
        n = len(tail)
        raw_d = tail[market].var() / max(tail[market].mean(), 0.5) if n >= 3 else self.league_disp(market)
        k = self.p["disp_shrink_games"]
        d = (n * raw_d + k * self.league_disp(market)) / (n + k)
        return Projection(mean=float(mean), disp=float(max(d, 1.0)), minutes=float(proj_min),
                          l10=float(vals[-10:].mean()), season=float(vals.mean()), games=len(g),
                          opp_factor=of, notes=notes)


def shrink(p: float, s: float) -> float:
    return 0.5 + (p - 0.5) * s


def market_probability(books: list[dict], line: float, disp: float) -> tuple[float | None, float | None, int]:
    """De-vig each book, convert to an implied mean, evaluate at the PrizePicks line."""
    mus, ws = [], []
    for b in books:
        po, pu = american_to_prob(b.get("over")), american_to_prob(b.get("under"))
        if po is None or pu is None:
            continue
        p_over = po / (po + pu)
        mu = implied_mean(p_over, b["point"], disp)
        if mu is not None:
            mus.append(mu)
            ws.append(2.0 if b["book"] == "pinnacle" else 1.0)
    if not mus:
        return None, None, 0
    mu = float(np.average(mus, weights=ws))
    return p_over_under(mu, disp, line)[0], mu, len(mus)
