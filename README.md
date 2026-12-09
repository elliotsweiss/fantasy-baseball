# Golden Shimmer league hub

Static site for the Golden Shimmer ESPN fantasy baseball league (10-team H2H categories).
Served by GitHub Pages from `docs/`. A GitHub Action (`.github/workflows/update.yml`) pulls ESPN data daily and rebuilds `docs/data/site.json`.

- `scripts/fetch_espn.py`: ESPN API to `data/league_<season>.json` (needs repo secrets `ESPN_S2` and `SWID`, because the league is private)
- `scripts/build.py`: standings, all-play luck, category strengths, playoff and payout odds (Monte Carlo), history and records
- `docs/index.html`: the site (no build step, no external libraries)

Run locally: `pip install -r requirements.txt && python scripts/build.py && python -m http.server -d docs`
