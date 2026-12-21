from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from ai_games_radar.sources import (
    GameItem,
    PlatformScanResult,
    download_astrocade_local_bundle,
    download_loopit_local_bundle,
    extract_game_package,
    scan_astrocade,
    scan_google_playground,
    scan_loopit,
    scan_roblox,
    scan_rosebud,
    scan_taptap_maker,
    slugify,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PACKAGES_DIR = DATA_DIR / "packages"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
REPORTS_DIR = REPO_ROOT / "reports" / "daily"
SEEN_FILE = DATA_DIR / "seen_games.json"
MANUAL_FEEDS_FILE = DATA_DIR / "manual_feeds.json"

CST = datetime.timezone(datetime.timedelta(hours=8))


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def format_metrics(metrics: Dict[str, Any]) -> str:
    parts: List[str] = []
    label_map = {
        "playing": "在线",
        "visits": "累计访问",
        "favorites": "收藏",
        "like_ratio_pct": "好评率",
        "plays": "游玩",
        "likes": "点赞",
        "clones": "二创",
        "weight": "热度权重",
    }
    for k, label in label_map.items():
        val = metrics.get(k)
        if val is None or val == "":
            continue
        if isinstance(val, int) and val >= 10000:
            val_str = f"{val / 10000:.1f}万"
        elif k == "like_ratio_pct":
            val_str = f"{val}%"
        else:
            val_str = str(val)
        parts.append(f"{label} {val_str}")
    return " / ".join(parts) if parts else "暂无公开热度数值"


def truncate(text: str, max_len: int = 110) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1] + "…"


def render_daily_report(
    scan_date: str,
    scan_time_str: str,
    platform_entries: List[Dict[str, Any]],
    limit: int,
) -> str:
    total_new = sum(len(p["new_games"]) for p in platform_entries)
    lines: List[str] = [
        f"# AI 小游戏爆款雷达日报（{scan_date}）",
        "",
        f"- **扫描时间**：`{scan_time_str}`（CST +0800）",
        f"- **扫描规则**：抓取各平台当前 Top {limit} 爆火游戏并与历史库去重，**仅报告当日新增爆款；不足 {limit} 款留白，不强行凑数**。",
        f"- **今日新增总计**：**{total_new} 款**",
        "",
        "## 各平台概览",
        "",
        "| 平台 | 抓取状态 | 当前 Top 10 数 | 今日新增爆款 | 说明 |",
        "| :--- | :--- | :---: | :---: | :--- |",
    ]

    for entry in platform_entries:
        res: PlatformScanResult = entry["result"]
        new_cnt = len(entry["new_games"])
        top_cnt = len(res.top_games)
        status_label = {
            "ok": "正常",
            "restricted": "受限（需登录/WAF）",
            "error": "抓取异常",
        }.get(res.status, res.status)
        note = res.note or ("正常获取" if res.status == "ok" else "")
        lines.append(
            f"| {res.platform_label} | {status_label} | {top_cnt} | **{new_cnt}** | {note} |"
        )

    lines.append("")

    for entry in platform_entries:
        res = entry["result"]
        new_items: List[Dict[str, Any]] = entry["new_games"]
        lines.append(f"## {res.platform_label}")
        lines.append("")
        lines.append(f"- **平台入口**：{res.homepage}")
        if res.status != "ok":
            lines.append(f"- **状态说明**：{res.note}")
            lines.append("- **今日新增**：（留白）")
            lines.append("")
            continue

        if not new_items:
            lines.append(
                f"- **今日新增**：0 款（当前 Top {len(res.top_games)} 均已在历史报告中出现，按规则留白）"
            )
            lines.append("")
            continue

        lines.append(
            f"- **今日新增**：{len(new_items)} / {limit} 款（其余留白）"
        )
        lines.append("")

        for item_wrap in new_items:
            g: GameItem = item_wrap["game"]
            pkg: Optional[Dict[str, Any]] = item_wrap.get("package")
            metrics_str = format_metrics(g.metrics)
            lines.append(f"### #{g.rank} {g.title}")
            lines.append(f"- **链接**：{g.url}")
            if g.creator:
                lines.append(f"- **创作者**：{g.creator}")
            if g.category:
                lines.append(f"- **分类/标签**：{g.category}")
            lines.append(f"- **热度**：{metrics_str}")
            if g.description:
                lines.append(f"- **玩法简介**：{truncate(g.description, 160)}")
            if pkg:
                rel_dir = Path(pkg["dir"]).relative_to(REPO_ROOT)
                arts = ", ".join(pkg.get("artifacts") or [])
                lines.append(f"- **复刻资料包**：`{rel_dir}`（文件：{arts}）")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def run_scan(
    scan_date: Optional[str] = None,
    limit: int = 10,
    download_packages: bool = True,
    dry_run: bool = False,
    sync_notion: bool = True,
) -> Dict[str, Any]:
    now = datetime.datetime.now(CST)
    date_str = scan_date or now.strftime("%Y-%m-%d")
    time_str = now.strftime("%Y-%m-%d %H:%M:%S")

    seen: Dict[str, Dict[str, Any]] = load_json(SEEN_FILE, {})
    manual_feeds: Dict[str, List[Dict[str, Any]]] = load_json(MANUAL_FEEDS_FILE, {})

    results: List[PlatformScanResult] = [
        scan_roblox(limit=limit),
        scan_google_playground(limit=limit, manual_feed=manual_feeds.get("google_playground")),
        scan_taptap_maker(limit=limit, manual_feed=manual_feeds.get("taptap_maker")),
        scan_rosebud(limit=limit),
        scan_loopit(limit=limit),
        scan_astrocade(limit=limit),
    ]

    platform_entries: List[Dict[str, Any]] = []
    snapshot_data: Dict[str, Any] = {"date": date_str, "scanned_at": time_str, "platforms": {}}

    for res in results:
        seen_platform = seen.setdefault(res.platform, {})
        new_games: List[Dict[str, Any]] = []

        for g in res.top_games[:limit]:
            if g.game_id not in seen_platform:
                pkg_info = None
                if download_packages and not dry_run:
                    folder_name = f"{date_str}_{slugify(g.title, fallback=g.game_id[:12])}_{slugify(g.game_id, fallback='id')[:12]}"
                    pkg_dir = PACKAGES_DIR / res.platform / folder_name
                    pkg_info = extract_game_package(g, pkg_dir)
                new_games.append({"game": g, "package": pkg_info})

                if not dry_run:
                    seen_platform[g.game_id] = {
                        "title": g.title,
                        "url": g.url,
                        "first_seen": date_str,
                        "last_seen": date_str,
                        "best_rank": g.rank,
                        "package_dir": str(Path(pkg_info["dir"]).relative_to(REPO_ROOT))
                        if pkg_info
                        else None,
                    }
            else:
                if not dry_run:
                    rec = seen_platform[g.game_id]
                    rec["last_seen"] = date_str
                    rec["best_rank"] = min(int(rec.get("best_rank") or g.rank), g.rank)

        platform_entries.append({"result": res, "new_games": new_games})
        snapshot_data["platforms"][res.platform] = {
            "status": res.status,
            "note": res.note,
            "top_ids": [g.game_id for g in res.top_games[:limit]],
            "new_ids": [x["game"].game_id for x in new_games],
        }

    report_md = render_daily_report(
        scan_date=date_str,
        scan_time_str=time_str,
        platform_entries=platform_entries,
        limit=limit,
    )

    report_path = REPORTS_DIR / f"{date_str}.md"
    notion_result: Optional[Dict[str, Any]] = None
    if not dry_run:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report_md, encoding="utf-8")
        save_json(SEEN_FILE, seen)
        save_json(SNAPSHOTS_DIR / f"{date_str}.json", snapshot_data)
        if sync_notion and (REPO_ROOT / ".env.notion").exists():
            try:
                from ai_games_radar.notion_sync import sync_to_notion

                notion_result = sync_to_notion()
            except Exception as exc:
                notion_result = {"error": f"{type(exc).__name__}: {exc}"}

    return {
        "date": date_str,
        "report_path": str(report_path),
        "total_new": sum(len(p["new_games"]) for p in platform_entries),
        "summary": {
            p["result"].platform: {
                "status": p["result"].status,
                "top_count": len(p["result"].top_games),
                "new_count": len(p["new_games"]),
            }
            for p in platform_entries
        },
        "notion_sync": notion_result,
    }


def backfill_local_bundles() -> Dict[str, Any]:
    """Backfill full local-only bundle/ directories for existing Astrocade and Loopit packages."""
    stats: Dict[str, Any] = {
        "astrocade": {"games": 0, "downloaded_assets": 0, "failed_assets": 0, "total_bytes": 0},
        "loopit": {"games": 0, "downloaded_assets": 0, "failed_assets": 0, "total_bytes": 0},
    }

    for platform in ("astrocade", "loopit"):
        plat_dir = PACKAGES_DIR / platform
        if not plat_dir.exists():
            continue
        for pkg_dir in sorted(p for p in plat_dir.iterdir() if p.is_dir()):
            if platform == "astrocade":
                summary = download_astrocade_local_bundle(pkg_dir)
            else:
                entry_url = ""
                man_path = pkg_dir / "assets_manifest.json"
                if man_path.exists():
                    try:
                        entry_url = json.loads(man_path.read_text(encoding="utf-8")).get("entry_url", "")
                    except Exception:
                        entry_url = ""
                summary = download_loopit_local_bundle(pkg_dir, entry_url=entry_url)

            # Update meta.json to remove moved legacy top-level code artifact names and attach bundle summary
            meta_path = pkg_dir / "meta.json"
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    arts = [a for a in (meta.get("artifacts") or []) if a not in ("game_code.html", "game_code.js", "index.html")]
                    meta["artifacts"] = arts
                    meta["local_bundle"] = summary
                    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass

            s = stats[platform]
            s["games"] += 1
            s["downloaded_assets"] += summary.get("downloaded_assets", 0)
            s["failed_assets"] += summary.get("failed_assets", 0)
            s["total_bytes"] += summary.get("total_bytes", 0)

    return stats


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Daily AI Mini-Game Radar scanner")
    parser.add_argument("--date", help="Override scan date (YYYY-MM-DD)")
    parser.add_argument("--limit", type=int, default=10, help="Max top games per platform (default: 10)")
    parser.add_argument("--no-packages", action="store_true", help="Skip downloading game content packages")
    parser.add_argument("--no-notion", action="store_true", help="Skip syncing results to Notion AIGame database")
    parser.add_argument("--dry-run", action="store_true", help="Run without writing reports/state/packages")
    parser.add_argument("--backfill-bundles", action="store_true", help="Download full local bundles for existing packages")
    args = parser.parse_args(argv)

    if args.backfill_bundles:
        outcome = backfill_local_bundles()
        print(json.dumps(outcome, ensure_ascii=False, indent=2))
        return 0

    outcome = run_scan(
        scan_date=args.date,
        limit=args.limit,
        download_packages=not args.no_packages,
        dry_run=args.dry_run,
        sync_notion=not args.no_notion,
    )
    print(json.dumps(outcome, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
