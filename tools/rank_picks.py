"""Score every PrizePicks line for today, rank by hit probability, build slips.

Reads: data/boxscores.csv, .tmp/slate.json, .tmp/injuries.json, .tmp/lines.json
Writes: .tmp/picks.json
Usage: python tools/rank_picks.py [--min-prob 0.56] [--top 15]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

import numpy as np
import pandas as pd

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from common import (BOX_CSV, BREAKEVEN_FLEX, BREAKEVEN_POWER2, INJURIES_JSON, LINES_JSON, PICKS_JSON,  # noqa: E402
                    SLATE_JSON, STAT_LABEL, norm_name, update_status)
from project_player import Projector, load_params, market_probability, p_over_under, shrink  # noqa: E402


def standard_line(pp_lines: list[float], anchor: float) -> tuple[float, list[float]]:
    """PrizePicks can post a standard line plus goblin/demon alt lines. Take the one closest
    to the sportsbook consensus (or our projection) as standard; the rest are alts."""
    pp = sorted(set(pp_lines))
    std = min(pp, key=lambda x: abs(x - anchor))
    return std, [x for x in pp if x != std]


def build_slips(picks: list[dict]) -> dict:
    power = [p for p in picks if p["prob"] >= BREAKEVEN_POWER2]
    p2 = pick_n_from(power, 2, 1)          # 2 legs from different games
    f6 = pick_n_from(picks, 6, 2)          # max 2 legs per game
    f5 = pick_n_from(picks, 5, 2) if not f6 else []
    res = {}
    if p2:
        res["power2"] = {"legs": [x["id"] for x in p2], "all_hit": float(np.prod([x["prob"] for x in p2]))}
    flex = f6 or f5
    if flex:
        res[f"flex{len(flex)}"] = {"legs": [x["id"] for x in flex],
                                   "avg_prob": float(np.mean([x["prob"] for x in flex]))}
    return res


def pick_n_from(picks, n, max_per_game):
    out, per_game = [], {}
    for p in picks:
        if per_game.get(p["game"], 0) >= max_per_game or any(o["player"] == p["player"] for o in out):
            continue
        out.append(p)
        per_game[p["game"]] = per_game.get(p["game"], 0) + 1
        if len(out) == n:
            return out
    return []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-prob", type=float, default=0.56)
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()

    slate = json.loads(SLATE_JSON.read_text())
    injuries = json.loads(INJURIES_JSON.read_text()) if INJURIES_JSON.exists() else []
    lines = json.loads(LINES_JSON.read_text())["lines"]
    date = slate["date"]
    box = pd.read_csv(BOX_CSV, dtype={"game_id": str, "player_id": str})
    box = box[box["date"] < date]
    params = load_params()
    proj = Projector(box, params)

    # player lookup: normalized name -> latest row
    latest = box.sort_values("date").groupby("player_id").tail(1)
    by_name = {norm_name(r.player): r for r in latest.itertuples()}
    team_game = {}
    for g in slate["games"]:
        team_game[g["home"]] = (g, g["away"], True)
        team_game[g["away"]] = (g, g["home"], False)
    inj_status = {i["player_id"]: i for i in injuries if i["player_id"]}
    out_ids = {pid for pid, i in inj_status.items() if i["status"].lower() == "out"}

    # minutes lost to OUT teammates who were still playing in the team's last game
    last_game = box.sort_values("date").groupby("team")["game_id"].last().to_dict()
    recent_min = box.groupby("player_id").apply(lambda g: g["min"].tail(10).mean(), include_groups=False).to_dict()
    missing_min = {}
    for team, gid in last_game.items():
        played = box[(box["game_id"] == gid) & (box["team"] == team)]
        missing_min[team] = float(sum(recent_min.get(pid, 0) for pid in played["player_id"] if pid in out_ids))

    picks, skipped = [], {"no_stats": 0, "not_on_slate": 0, "out": 0, "no_projection": 0, "likely_alt_line": 0}
    for ln in lines:
        r = by_name.get(ln["player_norm"])
        if r is None:
            skipped["no_stats"] += 1
            continue
        if r.team not in team_game:
            skipped["not_on_slate"] += 1
            continue
        if r.player_id in out_ids:
            skipped["out"] += 1
            continue
        game, opp, home = team_game[r.team]
        rest = (datetime.strptime(date, "%Y-%m-%d") - datetime.strptime(r.date, "%Y-%m-%d")).days - 1
        pr = proj.project(r.player_id, ln["market"], opp, home, rest, missing_min.get(r.team, 0))
        if pr is None:
            skipped["no_projection"] += 1
            continue
        anchor = float(np.median([b["point"] for b in ln["books"]])) if ln["books"] else pr.mean
        line, alts = standard_line(ln["pp_lines"], anchor)
        # A line far from the sportsbooks (or, with no books, from our projection) is almost
        # always a goblin/demon alt line: different payout, and only Overs allowed. Skip it.
        if abs(line - anchor) / max(anchor, 4.0) > 0.2:
            skipped["likely_alt_line"] += 1
            continue
        m_over, m_under, push = p_over_under(pr.mean, pr.disp, line)
        m_over, m_under = shrink(m_over, params["model_shrink"]), shrink(m_under, params["model_shrink"])
        mk_over, mk_mu, n_books = market_probability(ln["books"], line, pr.disp)
        if mk_over is not None:
            w = params["market_weight"]
            p_over = w * mk_over + (1 - w) * m_over
            p_under = w * (1 - mk_over - push) + (1 - w) * m_under
        else:
            # No sportsbook to confirm: treat the PrizePicks line as a weaker ~50/50 market so
            # model-only picks don't outrank book-confirmed ones on model confidence alone.
            w = params["pp_line_weight"]
            p_over = w * (1 - push) / 2 + (1 - w) * m_over
            p_under = w * (1 - push) / 2 + (1 - w) * m_under
        side = "Over" if p_over >= p_under else "Under"
        prob = max(p_over, p_under)

        stat = ln["market"]
        reason = [f"L10 avg {pr.l10:.1f}, season {pr.season:.1f}",
                  f"projects {pr.mean:.1f} in ~{pr.minutes:.0f} min"]
        if abs(pr.opp_factor - 1) >= 0.03:
            reason.append(f"{opp} allows {(pr.opp_factor - 1) * 100:+.0f}% to {r.pos or 'his position'}")
        if mk_mu is not None:
            reason.append(f"{n_books} books imply {mk_mu:.1f}")
        else:
            reason.append("no sportsbook line (model only)")
        reason += pr.notes
        inj = inj_status.get(r.player_id)
        picks.append({
            "id": f"{r.player_id}-{stat}",
            "date": date, "player": r.player, "player_id": r.player_id, "team": r.team, "opp": opp,
            "home": home, "game": game["game_id"], "start": game["start_et"],
            "market": stat, "stat": STAT_LABEL[stat], "line": line, "alt_lines": alts,
            "side": side, "prob": round(prob, 4), "model_prob": round(m_over if side == "Over" else m_under, 4),
            "market_prob": None if mk_over is None else round(mk_over if side == "Over" else 1 - mk_over - push, 4),
            "projection": round(pr.mean, 2), "edge": round(prob - BREAKEVEN_FLEX, 4),
            "power_ok": prob >= BREAKEVEN_POWER2,
            "injury": f"{inj['status']} ({inj['detail']})" if inj else "",
            "reason": "; ".join(reason),
        })

    picks.sort(key=lambda p: p["prob"], reverse=True)
    # one stat per player in the headline list (correlated otherwise)
    seen, top = set(), []
    for p in picks:
        if p["prob"] < args.min_prob or p["player"] in seen or p["injury"]:
            continue
        top.append(p)
        seen.add(p["player"])
        if len(top) == args.top:
            break
    slips = build_slips(top)
    PICKS_JSON.write_text(json.dumps({"date": date, "top": top, "all": picks, "slips": slips,
                                      "skipped": skipped, "params": params}, indent=2))
    msg = f"{len(picks)} props scored, {len(top)} above {args.min_prob:.0%}; skipped {skipped}"
    print(msg)
    update_status("rank", True, msg)


if __name__ == "__main__":
    main()
