# Workflow: Daily NBA PrizePicks picks

## Objective
Every morning, score every PrizePicks NBA line, publish the most probable overs/unders to the
dashboard (GitHub Pages, `docs/`), and grade yesterday's picks so the track record stays honest.

## Runs automatically
`.github/workflows/daily.yml`, five triggers from 14:47 to 16:07 UTC (9:47–11:07am ET / 6:47–8:07am PT in
winter, an hour later in summer). The user is on Pacific time. GitHub can start scheduled runs late: on
2026-12-16 the 15:00 UTC run started 7.5 hours late, re-pulled moved lines and replaced the morning's picks.
Dec 17–20 the single 14:47 trigger still started at ~19:00 UTC (2pm ET), every day. So there are now five
triggers: the first one GitHub actually starts does the work, and a `check` job skips any scheduled run when
`docs/picks.json` already has picks for today (ET), so the extras cost no credits. If the morning run found no lines, a late run still goes ahead. Manual runs always go ahead and
replace that day's ungraded picks. Manual run: GitHub → Actions →
"Daily NBA picks" → Run workflow. Locally, run the same steps from the repo root:

| # | Tool | Output |
|---|------|--------|
| 1 | `python tools/fetch_stats.py` | appends new games to `data/boxscores.csv` (ESPN) |
| 2 | `python tools/grade_picks.py` | fills `actual`/`outcome` in `data/history.csv` |
| 3 | `python tools/fetch_slate.py` | `.tmp/slate.json`, `.tmp/injuries.json` (ESPN) |
| 4 | `python tools/fetch_lines.py` | `.tmp/lines.json` (The Odds API: PrizePicks + 9 books) |
| 5 | `python tools/rank_picks.py` | `.tmp/picks.json` |
| 6 | `python tools/build_dashboard.py` | logs today's top picks to history; writes `docs/picks.json`, `docs/history.json` |

Steps 4–5 may fail without killing the run. The dashboard then shows a warning banner from `.tmp/status.json`.

## Inputs / secrets
- `ODDS_API_KEY`: GitHub secret (and `.env` locally). Free tier = 500 credits/month.
- `ODDS_MARKETS`: GitHub variable, optional. Each market costs 1 credit per game.
  Two markets × ~7 games/day ≈ 430 credits/month. A third market goes over the free tier.
- No key? `python tools/fetch_lines.py --lines-file my_lines.csv` (columns `player,market,line`).

## Model (tools/project_player.py)
Recent-weighted per-minute rate × projected minutes × opponent-allowed factor (by G/F/C) × home/away
→ negative binomial with the player's own dispersion → P(over). Model probability is shrunk toward 50%
by `model_shrink` (in `data/calibration.json`, fit by the backtest). When sportsbooks list the prop, each
is de-vigged, converted to an implied mean, and evaluated at the PrizePicks line. The blend is
65% market and 35% model (`market_weight`). With no sportsbook line, the PrizePicks line itself is
treated as a ~50/50 market at 35% weight (`pp_line_weight`), so model-only picks don't outrank
book-confirmed ones on model confidence alone (added 2026-12-16: the first day's top 5 were all model-only).
That 35% is a judgment call, not fitted: revisit once graded history has ~100+ model-only picks
(their reason says "no sportsbook line").

Headline list: one prop per player, prob ≥ 56%, players with any injury tag excluded.
Slips: 2-pick Power uses only picks ≥ 57.7%, from different games. Flex uses at most 2 legs per game.

## Known constraints / lessons
- **Run time is ~10am ET on purpose (decided 2026-12-15).** We tried 5pm, then switched back after the
  first slate: all 4 tracked picks (Wembanyama O, DeRozan U, Cissoko U, M. Thomas O) saw PrizePicks
  move its line toward our side after the run. Submitted lineups keep their lines, so the edge comes from
  playing early lines before they move. Players who don't play are removed, not graded as losses. The
  remaining risk is late minutes cuts. The user should play soon after the run and skip any pick whose line
  has already moved against it. Keep tracking line moves: if most go our way, the timing works.
- The bot checks once a day, so it catches slow PrizePicks-vs-books differences, not the fast ones
  right after news. Real-time checking would need a paid Odds API plan.
- **PrizePicks' own API (api.prizepicks.com) is behind a captcha bot-check.** Don't scrape it.
  The Odds API's `prizepicks` bookmaker is the legitimate source.
- **ESPN returns 403 when the User-Agent contains "bot".** `common.UA` sends only an Accept header.
- Naming ≤10 bookmakers is billed as 1 region (cheaper than `regions=us,us_dfs`).
- PrizePicks may post goblin/demon alt lines. The line closest to the sportsbook consensus is treated
  as standard. Any line more than 20% from the books (or our projection) is skipped as a likely alt.
- The "teammates out" minutes boost is capped at +4 min. There's no historical injury data to backtest it.
- Backtest (2025-26, stand-in lines): calibration is good after shrink 0.687. Hit rates there are
  inflated: stand-in lines sit above the median, so unders look easy. Trust only graded live history.

## Decision rule for spending money
Don't recommend paid data or real stakes until `docs/history.json` shows ≥300 graded picks
with a hit rate above 54.2% (Flex) and calibration bands roughly matching their predictions.
