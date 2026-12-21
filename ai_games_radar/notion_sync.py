from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = REPO_ROOT / ".env.notion"
DATA_DIR = REPO_ROOT / "data"
SEEN_FILE = DATA_DIR / "seen_games.json"
NOTION_CFG_FILE = DATA_DIR / "notion_config.json"

DEFAULT_PARENT_PAGE_ID = "43a38ef2-6ca3-80bf-913f-c01d04e590cf"  # AIGame
NOTION_VERSION = "2022-06-28"
NOTION_BASE = "https://api.notion.com/v1"

PLATFORM_DISPLAY = {
    "roblox": "Roblox",
    "google_playground": "Google Playground",
    "taptap_maker": "TapTap 制造",
    "rosebud": "Rosebud AI",
    "loopit": "Loopit",
    "astrocade": "Astrocade",
}


def load_notion_token() -> str:
    if not ENV_FILE.exists():
        raise FileNotFoundError(f"Missing Notion env file: {ENV_FILE}")
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k.startswith("export "):
            k = k[len("export ") :].strip()
        if "NOTION" in k.upper():
            tok = v.strip().strip('"').strip("'")
            if tok:
                return tok
    raise RuntimeError("No NOTION token found in .env.notion")


def notion_request(
    method: str,
    path: str,
    token: str,
    payload: Optional[Dict[str, Any]] = None,
    retries: int = 3,
) -> Dict[str, Any]:
    url = NOTION_BASE + path
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                retry_after = float(exc.headers.get("Retry-After") or (1.5 * (attempt + 1)))
                time.sleep(min(retry_after, 5.0))
                continue
            raise RuntimeError(f"Notion API {method} {path} HTTP {exc.code}: {body[:400]}")
    raise RuntimeError(f"Notion API {method} {path} failed after {retries} retries")


def _rt(text: str, max_len: int = 1900) -> List[Dict[str, Any]]:
    txt = (text or "").strip()
    if not txt:
        return []
    if len(txt) > max_len:
        txt = txt[: max_len - 1] + "…"
    return [{"type": "text", "text": {"content": txt}}]


def load_config() -> Dict[str, Any]:
    if NOTION_CFG_FILE.exists():
        try:
            return json.loads(NOTION_CFG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"parent_page_id": DEFAULT_PARENT_PAGE_ID}


def save_config(cfg: Dict[str, Any]) -> None:
    NOTION_CFG_FILE.parent.mkdir(parents=True, exist_ok=True)
    NOTION_CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ensure_database(token: str, parent_page_id: str) -> Tuple[str, str, bool]:
    """Return (database_id, database_url, created_new)."""
    cfg = load_config()
    existing_db_id = cfg.get("database_id")
    if existing_db_id:
        try:
            db = notion_request("GET", f"/databases/{existing_db_id}", token)
            if not db.get("archived"):
                return existing_db_id, db.get("url", ""), False
        except Exception:
            pass

    # Check if AIGame page already has a child database named AI 爆款小游戏复刻库
    children = notion_request("GET", f"/blocks/{parent_page_id}/children?page_size=100", token)
    for blk in children.get("results", []):
        if blk.get("type") == "child_database":
            title = blk.get("child_database", {}).get("title", "")
            if "AI 爆款小游戏复刻库" in title:
                db_id = blk["id"]
                db = notion_request("GET", f"/databases/{db_id}", token)
                cfg["parent_page_id"] = parent_page_id
                cfg["database_id"] = db_id
                cfg["database_url"] = db.get("url", "")
                save_config(cfg)
                return db_id, db.get("url", ""), False

    # Add a brief guide callout above the inline database
    notion_request(
        "PATCH",
        f"/blocks/{parent_page_id}/children",
        token,
        {
            "children": [
                {
                    "object": "block",
                    "type": "callout",
                    "callout": {
                        "icon": {"type": "emoji", "emoji": "🎮"},
                        "rich_text": _rt(
                            "每日 10:00 自动扫描 6 大 AI 小游戏平台新增 Top 10 爆款并增量同步。"
                            "勾选【是否复刻】后，【复刻后道具】列会自动展示对应的复刻道具/素材与本地复刻包信息；"
                            "也可在【原游戏录屏】列直接上传录屏视频。"
                        ),
                    },
                }
            ]
        },
    )

    formula_expr = (
        'if(prop("是否复刻"), '
        'if(length(prop("复刻道具配置")) > 0, prop("复刻道具配置"), '
        '"已标记复刻｜复刻包：" + prop("复刻资料包")), "")'
    )

    db_payload = {
        "parent": {"type": "page_id", "page_id": parent_page_id},
        "is_inline": True,
        "icon": {"type": "emoji", "emoji": "🕹️"},
        "title": _rt("AI 爆款小游戏复刻库"),
        "properties": {
            "游戏名": {"title": {}},
            "平台": {
                "select": {
                    "options": [
                        {"name": "Roblox", "color": "blue"},
                        {"name": "Rosebud AI", "color": "purple"},
                        {"name": "Loopit", "color": "green"},
                        {"name": "Astrocade", "color": "orange"},
                        {"name": "Google Playground", "color": "red"},
                        {"name": "TapTap 制造", "color": "yellow"},
                    ]
                }
            },
            "链接": {"url": {}},
            "原游戏录屏": {"files": {}},
            "是否复刻": {"checkbox": {}},
            "复刻后道具": {"formula": {"expression": formula_expr}},
            "复刻道具配置": {"rich_text": {}},
            "复刻资料包": {"rich_text": {}},
            "榜单排名": {"number": {"format": "number"}},
            "热度": {"rich_text": {}},
            "发现日期": {"date": {}},
        },
    }

    created = notion_request("POST", "/databases", token, db_payload)
    db_id = created["id"]
    db_url = created.get("url", "")
    cfg["parent_page_id"] = parent_page_id
    cfg["database_id"] = db_id
    cfg["database_url"] = db_url
    save_config(cfg)
    return db_id, db_url, True


def fetch_existing_urls(token: str, database_id: str) -> Dict[str, str]:
    """Return map of existing game URL (and title::platform fallback) -> page_id."""
    existing: Dict[str, str] = {}
    cursor: Optional[str] = None
    while True:
        payload: Dict[str, Any] = {"page_size": 100}
        if cursor:
            payload["start_cursor"] = cursor
        resp = notion_request("POST", f"/databases/{database_id}/query", token, payload)
        for page in resp.get("results", []):
            props = page.get("properties", {})
            url_val = (props.get("链接") or {}).get("url")
            if url_val:
                existing[url_val] = page["id"]
            title_arr = (props.get("游戏名") or {}).get("title") or []
            title_val = "".join(t.get("plain_text", "") for t in title_arr)
            plat_val = ((props.get("平台") or {}).get("select") or {}).get("name", "")
            if title_val:
                existing[f"{plat_val}::{title_val}"] = page["id"]
        if not resp.get("has_more"):
            break
        cursor = resp.get("next_cursor")
    return existing


def _format_metrics(metrics: Dict[str, Any]) -> str:
    parts: List[str] = []
    labels = [
        ("playing", "在线"),
        ("visits", "访问"),
        ("plays", "游玩"),
        ("likes", "点赞"),
        ("clones", "二创"),
        ("favorites", "收藏"),
        ("like_ratio_pct", "好评率"),
        ("weight", "权重"),
    ]
    for k, label in labels:
        v = metrics.get(k)
        if v is None or v == "":
            continue
        if isinstance(v, int) and v >= 10000:
            s = f"{v / 10000:.1f}万"
        elif k == "like_ratio_pct":
            s = f"{v}%"
        else:
            s = str(v)
        parts.append(f"{label} {s}")
    return " / ".join(parts) if parts else "暂无公开数值"


def _build_clone_props_summary(pkg_dir: Optional[Path], meta: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Build initial clone props/items summary from extracted game package artifacts."""
    extracted_items: List[str] = []
    if pkg_dir and pkg_dir.exists():
        # Astrocade asset_map.json contains explicit item/asset names & AI prompts
        asset_map_file = pkg_dir / "asset_map.json"
        if asset_map_file.exists():
            try:
                amap = json.loads(asset_map_file.read_text(encoding="utf-8"))
                if isinstance(amap, dict):
                    for k, v in list(amap.items())[:12]:
                        atype = v.get("type", "") if isinstance(v, dict) else ""
                        extracted_items.append(f"{k}({atype})" if atype else str(k))
            except Exception:
                pass
        # Rosebud files_manifest.json lists code/design files
        files_manifest = pkg_dir / "files_manifest.json"
        if not extracted_items and files_manifest.exists():
            try:
                flist = json.loads(files_manifest.read_text(encoding="utf-8"))
                if isinstance(flist, list):
                    for f in flist[:10]:
                        p = f.get("path") if isinstance(f, dict) else str(f)
                        if p:
                            extracted_items.append(p)
            except Exception:
                pass
        # Loopit assets_manifest.json
        loopit_manifest = pkg_dir / "assets_manifest.json"
        if not extracted_items and loopit_manifest.exists():
            extracted_items.append("index.html (HTML5 完整入口包)")

    rel_pkg = str(pkg_dir.relative_to(REPO_ROOT)) if pkg_dir and pkg_dir.exists() else ""
    if extracted_items:
        summary = f"复刻道具/素材参考：{', '.join(extracted_items[:8])}｜资料包：{rel_pkg}"
    elif rel_pkg:
        summary = f"复刻参考已就绪（待拆解道具）｜资料包：{rel_pkg}"
    else:
        summary = "待补充复刻道具"
    return summary, extracted_items


def _collect_local_records() -> List[Dict[str, Any]]:
    if not SEEN_FILE.exists():
        return []
    seen = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    records: List[Dict[str, Any]] = []
    for platform, games_map in seen.items():
        if not isinstance(games_map, dict):
            continue
        for gid, rec in games_map.items():
            pkg_rel = rec.get("package_dir")
            pkg_dir = (REPO_ROOT / pkg_rel) if pkg_rel else None
            meta: Dict[str, Any] = {}
            if pkg_dir and (pkg_dir / "meta.json").exists():
                try:
                    meta = json.loads((pkg_dir / "meta.json").read_text(encoding="utf-8"))
                except Exception:
                    meta = {}
            records.append(
                {
                    "platform": platform,
                    "platform_name": PLATFORM_DISPLAY.get(platform, platform),
                    "game_id": gid,
                    "title": meta.get("title") or rec.get("title") or gid,
                    "url": meta.get("url") or rec.get("url") or "",
                    "rank": meta.get("rank") or rec.get("best_rank") or 0,
                    "first_seen": rec.get("first_seen"),
                    "creator": meta.get("creator") or "",
                    "category": meta.get("category") or "",
                    "description": meta.get("description") or "",
                    "metrics": meta.get("metrics") or {},
                    "thumbnail_url": meta.get("thumbnail_url") or "",
                    "artifacts": meta.get("artifacts") or [],
                    "pkg_rel": pkg_rel or "",
                    "pkg_dir": pkg_dir,
                    "meta": meta,
                }
            )
    # Stable ordering: platform order, then rank
    plat_order = list(PLATFORM_DISPLAY.keys())
    records.sort(
        key=lambda r: (
            plat_order.index(r["platform"]) if r["platform"] in plat_order else 99,
            int(r["rank"] or 999),
            r["title"],
        )
    )
    return records


def sync_to_notion(parent_page_id: Optional[str] = None) -> Dict[str, Any]:
    token = load_notion_token()
    cfg = load_config()
    pid = parent_page_id or cfg.get("parent_page_id") or DEFAULT_PARENT_PAGE_ID

    db_id, db_url, created_new = ensure_database(token, pid)
    existing = fetch_existing_urls(token, db_id)
    records = _collect_local_records()

    added = 0
    skipped = 0
    errors: List[str] = []

    for rec in records:
        key_url = rec["url"]
        key_fallback = f"{rec['platform_name']}::{rec['title']}"
        if (key_url and key_url in existing) or (key_fallback in existing):
            skipped += 1
            continue

        clone_summary, extracted_items = _build_clone_props_summary(rec["pkg_dir"], rec["meta"])
        metrics_str = _format_metrics(rec["metrics"])
        pkg_text = rec["pkg_rel"]
        if rec["artifacts"]:
            pkg_text = f"{rec['pkg_rel']} ({', '.join(rec['artifacts'])})"

        # Check if Rosebud published_project.json has a preview_video URL
        video_files: List[Dict[str, Any]] = []
        if rec["pkg_dir"] and (rec["pkg_dir"] / "published_project.json").exists():
            try:
                proj = json.loads((rec["pkg_dir"] / "published_project.json").read_text(encoding="utf-8"))
                pv = proj.get("preview_video")
                if isinstance(pv, str) and pv.startswith("http"):
                    video_files.append({"name": f"{rec['title'][:40]}_preview", "external": {"url": pv}})
            except Exception:
                pass

        properties: Dict[str, Any] = {
            "游戏名": {"title": _rt(rec["title"], 200)},
            "平台": {"select": {"name": rec["platform_name"]}},
            "是否复刻": {"checkbox": False},
            "复刻道具配置": {"rich_text": _rt(clone_summary, 1800)},
            "复刻资料包": {"rich_text": _rt(pkg_text, 1800)},
            "榜单排名": {"number": int(rec["rank"] or 0)},
            "热度": {"rich_text": _rt(metrics_str, 400)},
        }
        if key_url and key_url.startswith("http"):
            properties["链接"] = {"url": key_url}
        if video_files:
            properties["原游戏录屏"] = {"files": video_files}
        if rec.get("first_seen"):
            properties["发现日期"] = {"date": {"start": rec["first_seen"]}}

        # Page body blocks for full cloning reference
        children: List[Dict[str, Any]] = [
            {
                "object": "block",
                "type": "heading_2",
                "heading_2": {"rich_text": _rt("玩法与基本信息")},
            },
            {
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": _rt(f"平台：{rec['platform_name']}（Top #{rec['rank']}）")},
            },
            {
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": _rt(f"创作者：{rec['creator'] or '未知'}｜分类/标签：{rec['category'] or '未标注'}")},
            },
            {
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": _rt(f"热度：{metrics_str}")},
            },
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": _rt(
                        rec["description"] or "（平台未提供文字简介，请结合原游戏链接与本地复刻资料包查看）"
                    )
                },
            },
            {
                "object": "block",
                "type": "heading_2",
                "heading_2": {"rich_text": _rt("复刻资料包与提取道具/资产")},
            },
            {
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": _rt(f"本地路径：{pkg_text or '无'}")},
            },
        ]
        if extracted_items:
            children.append(
                {
                    "object": "block",
                    "type": "bulleted_list_item",
                    "bulleted_list_item": {
                        "rich_text": _rt("已提取素材/道具/文件清单：" + ", ".join(extracted_items))
                    },
                }
            )

        page_payload: Dict[str, Any] = {
            "parent": {"database_id": db_id},
            "properties": properties,
            "children": children,
        }
        if rec["thumbnail_url"] and rec["thumbnail_url"].startswith("http"):
            page_payload["cover"] = {"type": "external", "external": {"url": rec["thumbnail_url"]}}

        try:
            notion_request("POST", "/pages", token, page_payload)
            added += 1
            if key_url:
                existing[key_url] = "created"
            existing[key_fallback] = "created"
            # Gentle rate limiting for Notion API (3 req/s guideline)
            time.sleep(0.35)
        except Exception as exc:
            errors.append(f"{rec['platform']}/{rec['title']}: {exc}")

    return {
        "database_id": db_id,
        "database_url": db_url,
        "created_database": created_new,
        "total_local_records": len(records),
        "added": added,
        "skipped": skipped,
        "errors": errors,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Sync AI Games Radar records to Notion AIGame database")
    parser.add_argument("--parent-page-id", default=None, help="Override Notion parent page ID")
    args = parser.parse_args(argv)
    result = sync_to_notion(parent_page_id=args.parent_page_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
