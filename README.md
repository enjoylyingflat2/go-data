# go-data

自得棋樂（職業圍棋網站）的資料管線：每天從 GoRatings 收錄的正式對局重算積分（GoRank），輸出 JSON。

Data pipeline for a non-profit Go (weiqi/baduk) website: daily professional game results (from goratings.org) → GoRank ratings (Glicko-2, daily periods) → JSON in `out/`.

- `data/scripts/` — scrape → parse → names → world titles → ratings
- `out/` — generated data (players, ratings history, head-to-head, honors, backtest)
- `data/archive/` — one snapshot per day of both GoRank and GoRatings ratings (for a fair forward test later)
- `.github/workflows/daily.yml` — runs every day at 20:30 UTC

The scripts are maintained in the private site repo and copied here by `tools/sync_data_repo.sh`.
