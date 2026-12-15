"""Grade past picks in data/history.csv against box scores.

outcome: hit / miss / push / void (player did not play) / blank (game not final yet)
Run AFTER fetch_stats.py so yesterday's box scores are in.
Usage: python tools/grade_picks.py
"""
from __future__ import annotations

import sys

import pandas as pd

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from common import BOX_CSV, HISTORY_CSV, MARKETS, et_date_str, update_status  # noqa: E402

HIST_COLS = ["date", "id", "player", "player_id", "team", "opp", "game", "market", "stat", "line",
             "side", "prob", "model_prob", "market_prob", "projection", "actual", "outcome"]


def load_history() -> pd.DataFrame:
    if HISTORY_CSV.exists():
        return pd.read_csv(HISTORY_CSV, dtype={"player_id": str, "game": str, "outcome": str})
    return pd.DataFrame(columns=HIST_COLS)


def main() -> None:
    hist = load_history()
    if hist.empty:
        print("No history yet")
        update_status("grade", True, "no history yet")
        return
    box = pd.read_csv(BOX_CSV, dtype={"game_id": str, "player_id": str})
    played = box.set_index(["game_id", "player_id"])
    finished_games = set(box["game_id"])
    today = et_date_str()
    graded = 0
    hist["outcome"] = hist["outcome"].fillna("")
    for i, r in hist.iterrows():
        if r["outcome"] or r["date"] >= today:
            continue
        key = (str(r["game"]), str(r["player_id"]))
        if key in played.index:
            row = played.loc[key]
            actual = float(sum(row[c] for c in MARKETS[r["market"]]))
            if actual == r["line"]:
                out = "push"
            elif (actual > r["line"]) == (r["side"] == "Over"):
                out = "hit"
            else:
                out = "miss"
            hist.at[i, "actual"] = actual
            hist.at[i, "outcome"] = out
            graded += 1
        elif str(r["game"]) in finished_games:
            hist.at[i, "outcome"] = "void"
            graded += 1
    hist.to_csv(HISTORY_CSV, index=False)
    done = hist[hist["outcome"].isin(["hit", "miss"])]
    msg = f"graded {graded} picks; record {int((done['outcome'] == 'hit').sum())}-{int((done['outcome'] == 'miss').sum())}"
    print(msg)
    update_status("grade", True, msg)


if __name__ == "__main__":
    main()
