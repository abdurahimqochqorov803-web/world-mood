# World Mood data

A daily estimate of how good life is in 202 countries and territories, for the World Mood app.

- `pipeline/daily.py` adds today's news, disasters, outbreaks, holidays and currency changes to each country's starting score. It runs four times a day (`.github/workflows/daily.yml`).
- `pipeline/data/baseline.csv` holds the starting scores: World Happiness Report 2026 surveys, older surveys brought up to date, and model estimates where no survey exists.
- `docs/` is the public website the app reads: `latest.json`, `history.json` and the privacy policy.

These are estimates, not measurements. The size of each daily effect is a careful rule of ours, written at the top of `daily.py`.
