"""Walk-forward backtest of the probability engine on a past season.

Historical PrizePicks lines are not free, so each prop gets a stand-in line:
the player's season-to-date average blended with his last 10, rounded to x.5.
That tests whether our probabilities are honest (calibration). It does NOT prove
profit against real PrizePicks lines: the graded paper-trading history does that.

Usage:
  python tools/backtest.py --box .tmp/box_2025_26.csv [--write-calibration]
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd
from scipy import optimize

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from common import BREAKEVEN_FLEX, BREAKEVEN_POWER2, TMP  # noqa: E402
from project_player import CALIBRATION_JSON, DEFAULTS, Projector, p_over_under, shrink  # noqa: E402

TEST_MARKETS = ["player_points", "player_rebounds", "player_assists", "player_threes",
                "player_points_rebounds_assists"]


def run(box: pd.DataFrame, start_after_days: int, step: int) -> pd.DataFrame:
    params = dict(DEFAULTS, model_shrink=1.0)
    dates = sorted(box["date"].unique())[start_after_days::step]
    rows = []
    for i, d in enumerate(dates):
        proj = Projector(box[box["date"] < d], params)
        today = box[box["date"] == d]
        prev_date = box[box["date"] < d].groupby("player_id")["date"].max().to_dict()
        for r in today.itertuples():
            g = proj.by_player.get(r.player_id)
            if g is None or len(g) < 10 or g["min"].tail(10).mean() < 20:
                continue
            rest = None
            if r.player_id in prev_date:
                rest = (pd.Timestamp(d) - pd.Timestamp(prev_date[r.player_id])).days - 1
            for mk in TEST_MARKETS:
                vals = g[mk].to_numpy(float)
                ref = 0.5 * vals.mean() + 0.5 * vals[-10:].mean()
                if ref < 1.5:
                    continue
                line = np.floor(ref) + 0.5
                pr = proj.project(r.player_id, mk, r.opp, bool(r.home), rest)
                if pr is None:
                    continue
                p_over = p_over_under(pr.mean, pr.disp, line)[0]
                actual = _actual(r, mk)
                rows.append({"date": d, "player": r.player, "market": mk, "line": line,
                             "mean": pr.mean, "p_over": p_over, "over": int(actual > line)})
        if i % 10 == 0:
            print(f"  {d}: {len(rows)} props so far", flush=True)
    return pd.DataFrame(rows)


def _actual(r, mk: str) -> float:
    from common import MARKETS
    return float(sum(getattr(r, c) for c in MARKETS[mk]))


def logloss(p, y):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def report(df: pd.DataFrame, s: float) -> str:
    df = df.copy()
    df["p"] = shrink(df["p_over"], s)
    df["side_prob"] = np.maximum(df["p"], 1 - df["p"])
    df["hit"] = np.where(df["p"] >= 0.5, df["over"], 1 - df["over"])
    out = [f"Props tested: {len(df):,}  (over rate {df['over'].mean():.3f})",
           f"Shrink factor s = {s:.3f}",
           f"Log loss: model {logloss(df['p'], df['over']):.4f} vs coin flip {logloss(np.full(len(df), 0.5), df['over']):.4f}",
           f"Brier:    model {np.mean((df['p'] - df['over'])**2):.4f} vs coin flip 0.2500", "",
           "Calibration (confidence of the side we'd pick -> how often it hit):",
           f"{'band':>12} {'n':>7} {'predicted':>10} {'actual':>8}"]
    bands = [0.5, 0.54, 0.56, 0.58, 0.6, 0.65, 0.7, 1.0]
    df["band"] = pd.cut(df["side_prob"], bands, right=False)
    for b, g in df.groupby("band", observed=True):
        out.append(f"{str(b):>12} {len(g):>7} {g['side_prob'].mean():>10.3f} {g['hit'].mean():>8.3f}")
    out.append("")
    for thr, name in [(BREAKEVEN_FLEX, "Flex breakeven 54.2%"), (0.56, "our 56% cutoff"),
                      (BREAKEVEN_POWER2, "Power breakeven 57.7%")]:
        g = df[df["side_prob"] >= thr]
        out.append(f"Picks >= {name}: n={len(g):,} hit rate {g['hit'].mean():.3f}")
    out.append("")
    out.append("By market (picks >= 56%):")
    for mk, g in df[df["side_prob"] >= 0.56].groupby("market"):
        out.append(f"  {mk:<34} n={len(g):>6} hit {g['hit'].mean():.3f}")
    out.append("\nCAVEAT: stand-in lines (season/L10 average), not real PrizePicks lines. Real lines are"
               "\nsharper, so real hit rates will be lower. Use this for calibration, not profit claims.")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--box", default=str(TMP / "box_2025_26.csv"))
    ap.add_argument("--start-after-days", type=int, default=20)
    ap.add_argument("--step", type=int, default=2, help="test every Nth date (speed)")
    ap.add_argument("--write-calibration", action="store_true")
    args = ap.parse_args()
    box = pd.read_csv(args.box, dtype={"game_id": str, "player_id": str})
    df = run(box, args.start_after_days, args.step)
    df.to_csv(TMP / "backtest_props.csv", index=False)
    s = optimize.minimize_scalar(lambda s: logloss(shrink(df["p_over"], s), df["over"]),
                                 bounds=(0.3, 1.2), method="bounded").x
    text = report(df, float(s))
    print(text)
    (TMP / "backtest_report.txt").write_text(text)
    if args.write_calibration:
        CALIBRATION_JSON.write_text(json.dumps({"model_shrink": round(float(s), 3),
                                                "fitted_on": args.box, "props": len(df)}, indent=2))
        print(f"\nWrote {CALIBRATION_JSON}")


if __name__ == "__main__":
    main()
