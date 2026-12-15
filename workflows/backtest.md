# Workflow: Backtest / recalibrate the model

## When
After changing anything in `tools/project_player.py`, or once a season (refit on the latest full season).

## Steps
1. Get a full past season of box scores (about 1 minute, ESPN, free):
   `python tools/fetch_stats.py --start 2025-10-21 --end 2026-04-12 --out .tmp/box_2025_26.csv`
2. Run: `python tools/backtest.py --box .tmp/box_2025_26.csv --step 3` (about 90 s).
   `--step 1` tests every date (slower, more props).
3. Read `.tmp/backtest_report.txt`. Check that log loss beats the coin flip and that each
   calibration band's "actual" is close to its "predicted".
4. If the model improved, save the new shrink factor: add `--write-calibration` (writes `data/calibration.json`).

## What it can and can't tell you
- Lines are stand-ins (season/L10 average rounded to x.5). This validates **probability calibration**,
  not profit. Real PrizePicks lines sit near the median and are sharper.
- No historical injuries or sportsbook odds, so the minutes boost and the market blend are untested here.
- Baseline 2025-26 results (step 3, 19,776 props): log loss 0.6842 vs 0.6931 for a coin flip. Fitted shrink: 0.687.

## Ideas to test next (keep only if the backtest improves)
- TimesFM (Google's time-series model) forecast of each player's stat series as an extra feature.
  It needs torch, which is too heavy for the daily Action, so test it locally first.
- Usage-rate redistribution when a high-usage teammate is out (not just minutes).
- Separate dispersion for starters vs. bench players.
