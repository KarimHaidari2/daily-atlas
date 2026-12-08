# Daily Atlas

A personal daily briefing: top news from many outlets, live markets, the world's most-listened podcasts with their original audio, and a daily report with a listening plan.

- **News** comes from public RSS feeds (BBC, Al Jazeera, NPR, The Guardian, CNBC, MarketWatch, The Hacker News, BleepingComputer and more). A GitHub Action refreshes it every 30 minutes and groups the same story across outlets.
- **Podcasts** come from Apple Podcasts' public charts (22 countries, 12 categories) plus curated lists, with episodes played straight from each show's own feed.
- **Markets** are live TradingView widgets.
- **Daily report** (`data/report.json`) is written each morning.

Install on a phone: open the site in Safari or Chrome and choose **Add to Home Screen**.

Run the updater locally: `python3 scripts/update.py news podcasts`
