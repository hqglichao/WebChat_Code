---
name: daily-ai-games-radar
description: >-
  Scan the 6 AI mini-game platforms (Roblox, Google Playground, TapTap Maker,
  Rosebud AI, Loopit, Astrocade) for daily newly trending Top-10 games,
  deduplicate against historical seen games, extract public game content/packages
  for cloning reference, and generate a daily report. Use when the user asks to
  scan trending AI games or when triggered by the daily 10:00 scheduled job.
---

# Daily AI Games Radar

Scans 6 AI mini-game platforms once per day and reports **only newly appearing Top-10 hit games** per platform.

## Covered Platforms

1. **Roblox** (`apis.roblox.com` + `games.roblox.com` Top Trending)
2. **Google Playground** (`playground.google`)
3. **TapTap 制造** (`maker.taptap.cn`)
4. **Rosebud AI** (`rosebud.ai/play` + public published projects API)
5. **Loopit** (`loopit.me` / `loopit.com.cn` + public playable HTML entry)
6. **Astrocade** (`www.astrocade.com` trending/top_picks + public `play.json.gz` bundle)

## Core Rules

1. **Strict Incremental Top-10 Rule**: Compare each platform's current Top-10 list against `data/seen_games.json`. Only report games not previously reported. **If fewer than 10 new games appear (including 0), leave the rest blank—never pad with older or lower-ranked games.**
2. **Compliance Boundary**: Only access publicly available pages and endpoints. Never bypass login walls, WAF challenges, or CAPTCHAs. If a platform is login/WAF-restricted (e.g., Google Playground or TapTap 制造), record its status honestly and leave blank unless public/manual entries are available.
3. **Cloning Reference Packages (Local Bundles, Remote Links Only)**:
   - Lightweight metadata and remote links (`meta.json`, `README.md`, `asset_map.json`, `assets_manifest.json`, `files_manifest.json`, `roblox_game.json`) are stored under `data/packages/<platform>/<date>_<slug>/` and tracked in Git.
   - Full playable source code and binary media/asset bundles (Astrocade `game_code.html` + downloaded `assets/*` + `asset_map_local.json`; Loopit `index.html` + downloaded `assets/*.js`, `*.css`, JSON/media) are stored under `bundle/` inside each game folder, kept locally and ignored by `.gitignore` so the GitHub remote stays lightweight with links only.

## Steps

1. Run the incremental scanner from the repository root (automatically syncs new games to the Notion `AIGame` database when `.env.notion` is present):
   ```bash
   cd /home/agentbridge/WeChat/Code && python3 -m ai_games_radar.scanner
   ```
2. Read the generated daily Markdown report at `reports/daily/YYYY-MM-DD.md` and confirm `notion_sync` status in the JSON output.
3. Deliver a concise Chinese summary to the user:
   - Total newly detected games today and per-platform counts.
   - For each platform with new games, list the new titles, rank, key popularity metrics, playable URL, and local package path.
   - For platforms with 0 new games or access restrictions, explicitly leave blank as requested.
   - Link the full daily report file.

## Scheduled Execution

Triggered daily at `10:00` (`CST +0800`) via the Antigravity `schedule` daemon cron (`0 10 * * *`). Daily diffs (reports, state, and lightweight packages) are automatically synced to GitHub at `00:00` by `auto-push-diff`.
