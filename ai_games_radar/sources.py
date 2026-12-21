from __future__ import annotations

import gzip
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
MAX_PACKAGE_BYTES = 4 * 1024 * 1024   # 4 MB cap per text/code file
MAX_ASSET_BYTES = 25 * 1024 * 1024    # 25 MB cap per local media/asset file
MAX_ASSETS_PER_GAME = 80              # Safety cap per game bundle


@dataclass
class GameItem:
    platform: str
    platform_label: str
    game_id: str
    title: str
    url: str
    rank: int
    description: str = ""
    creator: str = ""
    category: str = ""
    metrics: Dict[str, Any] = field(default_factory=dict)
    thumbnail_url: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PlatformScanResult:
    platform: str
    platform_label: str
    homepage: str
    status: str  # "ok", "restricted", "error"
    note: str = ""
    top_games: List[GameItem] = field(default_factory=list)


def _ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context()


def http_get_bytes(
    url: str,
    timeout: int = 20,
    max_bytes: int = 4 * 1024 * 1024,
    headers: Optional[Dict[str, str]] = None,
    _redirects: int = 0,
) -> Tuple[int, str, bytes]:
    if _redirects > 5:
        raise RuntimeError(f"Too many redirects for {url}")
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/json,*/*",
        "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            return resp.status, resp.geturl(), resp.read(max_bytes)
    except urllib.error.HTTPError as exc:
        loc = exc.headers.get("Location")
        if exc.code in (301, 302, 303, 307, 308) and loc:
            next_url = urllib.parse.urljoin(url, loc)
            return http_get_bytes(
                next_url,
                timeout=timeout,
                max_bytes=max_bytes,
                headers=headers,
                _redirects=_redirects + 1,
            )
        body = exc.read(8192)
        return exc.code, url, body


def http_get_text(url: str, timeout: int = 20, max_bytes: int = 4 * 1024 * 1024) -> Tuple[int, str, str]:
    status, final_url, raw = http_get_bytes(url, timeout=timeout, max_bytes=max_bytes)
    return status, final_url, raw.decode("utf-8", errors="replace")


def extract_balanced_json(text: str, start_idx: int) -> Optional[str]:
    """Extract a balanced JSON object/array starting at start_idx ('{' or '[')."""
    if start_idx < 0 or start_idx >= len(text):
        return None
    opener = text[start_idx]
    if opener == "{":
        closer = "}"
    elif opener == "[":
        closer = "]"
    else:
        return None

    depth = 0
    in_str = False
    escaped = False
    for i in range(start_idx, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return text[start_idx : i + 1]
    return None


def unescape_rsc_html(html: str) -> str:
    """Decode escaped JSON embedded in Next.js RSC script strings."""
    return html.replace('\\"', '"').replace("\\\\", "\\")


def slugify(text: str, fallback: str = "game") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "-", text.strip()).strip("-_")
    if not cleaned:
        return fallback
    return cleaned[:64]


# ---------------------------------------------------------------------------
# 1. Roblox (Public Explore + Games API)
# ---------------------------------------------------------------------------
def scan_roblox(limit: int = 10) -> PlatformScanResult:
    res = PlatformScanResult(
        platform="roblox",
        platform_label="Roblox (Top Trending)",
        homepage="https://www.roblox.com/charts",
        status="ok",
    )
    try:
        st, _, body = http_get_text(
            "https://apis.roblox.com/explore-api/v1/get-sort-content"
            "?sessionId=daily-ai-games-radar&sortId=top-trending"
        )
        if st != 200:
            res.status = "error"
            res.note = f"Explore API returned HTTP {st}"
            return res

        payload = json.loads(body)
        raw_games = payload.get("games", [])[:limit]
        universe_ids = [str(g["universeId"]) for g in raw_games if g.get("universeId")]

        details_by_uid: Dict[int, Dict[str, Any]] = {}
        if universe_ids:
            detail_url = (
                "https://games.roblox.com/v1/games?universeIds="
                + ",".join(universe_ids)
            )
            st_d, _, body_d = http_get_text(detail_url)
            if st_d == 200:
                for item in json.loads(body_d).get("data", []):
                    details_by_uid[int(item["id"])] = item

        for rank, g in enumerate(raw_games, 1):
            uid = int(g["universeId"])
            root_place_id = g.get("rootPlaceId") or details_by_uid.get(uid, {}).get("rootPlaceId")
            det = details_by_uid.get(uid, {})
            up = int(g.get("totalUpVotes") or 0)
            down = int(g.get("totalDownVotes") or 0)
            like_ratio = round(up * 100.0 / (up + down), 1) if (up + down) > 0 else None

            res.top_games.append(
                GameItem(
                    platform="roblox",
                    platform_label=res.platform_label,
                    game_id=str(uid),
                    title=str(g.get("name") or det.get("name") or f"Universe {uid}"),
                    url=f"https://www.roblox.com/games/{root_place_id}" if root_place_id else res.homepage,
                    rank=rank,
                    description=(det.get("description") or "").strip(),
                    creator=(det.get("creator") or {}).get("name", ""),
                    category=det.get("genre") or "",
                    metrics={
                        "playing": g.get("playerCount", det.get("playing")),
                        "visits": det.get("visits"),
                        "favorites": det.get("favoritedCount"),
                        "up_votes": up,
                        "down_votes": down,
                        "like_ratio_pct": like_ratio,
                    },
                    extra={
                        "universe_id": uid,
                        "root_place_id": root_place_id,
                        "created": det.get("created"),
                        "updated": det.get("updated"),
                        "raw_detail": det,
                    },
                )
            )
        return res
    except Exception as exc:
        res.status = "error"
        res.note = f"{type(exc).__name__}: {exc}"
        return res


# ---------------------------------------------------------------------------
# 2. Rosebud AI (https://rosebud.ai/play + Public Published Projects API)
# ---------------------------------------------------------------------------
def scan_rosebud(limit: int = 10) -> PlatformScanResult:
    res = PlatformScanResult(
        platform="rosebud",
        platform_label="Rosebud AI (Popular Games)",
        homepage="https://rosebud.ai/play",
        status="ok",
    )
    try:
        st, _, html = http_get_text("https://rosebud.ai/play")
        if st != 200:
            res.status = "error"
            res.note = f"HTTP {st} fetching rosebud.ai/play"
            return res

        unesc = unescape_rsc_html(html)
        marker = '"title":"Popular games","games":'
        idx = unesc.find(marker)
        if idx == -1:
            # Fallback to Featured games if Popular games header moved
            marker = '"title":"Featured games","games":'
            idx = unesc.find(marker)
        if idx == -1:
            res.status = "error"
            res.note = "Could not locate Popular games array in SSR HTML"
            return res

        arr_start = idx + len(marker)
        arr_text = extract_balanced_json(unesc, arr_start)
        if not arr_text:
            res.status = "error"
            res.note = "Failed to extract balanced JSON array for Rosebud games"
            return res

        games_raw = json.loads(arr_text)[:limit]
        for rank, g in enumerate(games_raw, 1):
            gid = str(g.get("id") or g.get("published_name") or rank)
            slug = g.get("published_name") or gid
            res.top_games.append(
                GameItem(
                    platform="rosebud",
                    platform_label=res.platform_label,
                    game_id=gid,
                    title=str(g.get("name") or slug),
                    url=f"https://rosebud.ai/play/{slug}",
                    rank=rank,
                    category=", ".join(g.get("tags") or []),
                    metrics={
                        "plays": g.get("plays_count"),
                        "likes": g.get("likes_count"),
                    },
                    thumbnail_url=g.get("preview_image") or "",
                    extra={
                        "published_name": slug,
                        "project_api_url": (
                            f"https://playground-gateway-v2-snduoq54tq-uc.a.run.app"
                            f"/api/published-projects/{gid}/"
                        ),
                    },
                )
            )
        return res
    except Exception as exc:
        res.status = "error"
        res.note = f"{type(exc).__name__}: {exc}"
        return res


# ---------------------------------------------------------------------------
# 3. Astrocade (https://www.astrocade.com/ SSR + play.json.gz)
# ---------------------------------------------------------------------------
def scan_astrocade(limit: int = 10) -> PlatformScanResult:
    res = PlatformScanResult(
        platform="astrocade",
        platform_label="Astrocade (Trending)",
        homepage="https://www.astrocade.com/",
        status="ok",
    )
    try:
        st, _, html = http_get_text("https://www.astrocade.com/")
        if st != 200:
            res.status = "error"
            res.note = f"HTTP {st} fetching astrocade.com"
            return res

        unesc = unescape_rsc_html(html)
        by_id: Dict[str, Tuple[str, Dict[str, Any]]] = {}
        used_sections: List[str] = []
        for section in ("trending", "top_picks", "recommended_for_you"):
            marker = f'"{section}":{{"games":'
            idx = unesc.find(marker)
            if idx == -1:
                continue
            arr_text = extract_balanced_json(unesc, idx + len(marker))
            if not arr_text:
                continue
            try:
                parsed = json.loads(arr_text)
            except json.JSONDecodeError:
                continue
            if not isinstance(parsed, list) or not parsed:
                continue
            used_sections.append(section)
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                gid = str(item.get("gameId") or item.get("id") or "")
                if gid and gid not in by_id:
                    by_id[gid] = (section, item)
            if len(by_id) >= limit and section in ("top_picks", "recommended_for_you"):
                break

        if not by_id:
            res.status = "error"
            res.note = "Could not locate trending/top_picks games array in SSR HTML"
            return res

        # Sort merged trending + top_picks by play count descending
        sorted_games = sorted(
            by_id.values(),
            key=lambda pair: int(pair[1].get("plays") or 0),
            reverse=True,
        )[:limit]

        res.note = f"source_sections={'+'.join(used_sections)}"
        for rank, (sec, g) in enumerate(sorted_games, 1):
            gid = str(g.get("gameId") or g.get("id") or rank)
            title = str(g.get("title") or gid)
            slug = slugify(title.lower(), fallback="game")
            res.top_games.append(
                GameItem(
                    platform="astrocade",
                    platform_label=res.platform_label,
                    game_id=gid,
                    title=title,
                    url=f"https://www.astrocade.com/games/{slug}/{gid}",
                    rank=rank,
                    description=(g.get("description") or "").strip(),
                    creator=str(g.get("username") or ""),
                    category=sec,
                    metrics={
                        "plays": g.get("plays"),
                    },
                    thumbnail_url=g.get("thumbnailUrl") or "",
                    extra={
                        "play_context_cdn_url": g.get("playContextCdnUrl") or "",
                        "full_context_cdn_url": g.get("contextCdnUrl") or "",
                    },
                )
            )
        return res
    except Exception as exc:
        res.status = "error"
        res.note = f"{type(exc).__name__}: {exc}"
        return res


# ---------------------------------------------------------------------------
# 4. Loopit (https://loopit.me/ SSR + Public Dist HTML Entry)
# ---------------------------------------------------------------------------
def scan_loopit(limit: int = 10) -> PlatformScanResult:
    res = PlatformScanResult(
        platform="loopit",
        platform_label="Loopit (loopit.me / loopit.com.cn)",
        homepage="https://loopit.me/",
        status="ok",
    )
    try:
        st, _, html = http_get_text("https://loopit.me/")
        if st != 200:
            res.status = "error"
            res.note = f"HTTP {st} fetching loopit.me"
            return res

        unesc = unescape_rsc_html(html)
        marker = '"playables":'
        idx = unesc.find(marker)
        if idx == -1:
            res.status = "error"
            res.note = "Could not locate playables array in loopit.me SSR HTML"
            return res

        arr_text = extract_balanced_json(unesc, idx + len(marker))
        if not arr_text:
            res.status = "error"
            res.note = "Failed to parse playables JSON array on loopit.me"
            return res

        playables = json.loads(arr_text)
        seen_slugs = set()
        combined: List[Dict[str, Any]] = []
        for g in playables:
            if isinstance(g, dict):
                slug = str(g.get("slug") or "")
                if slug:
                    seen_slugs.add(slug)
                combined.append(g)

        # Supplement up to `limit` using homepage JSON-LD ItemList + public game pages
        if len(combined) < limit:
            ld_marker = '"itemListElement":'
            ld_idx = html.find(ld_marker)
            if ld_idx != -1:
                ld_arr = extract_balanced_json(html, ld_idx + len(ld_marker))
                if ld_arr:
                    try:
                        ld_items = json.loads(ld_arr)
                    except json.JSONDecodeError:
                        ld_items = []
                    for it in ld_items:
                        if len(combined) >= limit:
                            break
                        url_str = str(it.get("url") or "")
                        m_slug = re.search(r"/play/game/([a-zA-Z0-9_-]+)", url_str)
                        if not m_slug:
                            continue
                        slug = m_slug.group(1)
                        if slug in seen_slugs:
                            continue
                        seen_slugs.add(slug)
                        # Fetch detail page to extract entry & metadata
                        detail_obj: Dict[str, Any] = {
                            "id": slug,
                            "slug": slug,
                            "title": {"en": it.get("name") or slug},
                        }
                        try:
                            st_d, _, d_html = http_get_text(url_str, timeout=12)
                            if st_d == 200:
                                d_unesc = unescape_rsc_html(d_html)
                                m_entry = re.search(
                                    r'"entry":"(https://cdn-cf\.loopit\.me/public/game/[^"]+)"',
                                    d_unesc,
                                )
                                if m_entry:
                                    detail_obj["entry"] = m_entry.group(1)
                                m_id = re.search(
                                    r'"id":"([0-9a-f-]{36})","slug":"' + re.escape(slug) + '"',
                                    d_unesc,
                                )
                                if m_id:
                                    detail_obj["id"] = m_id.group(1)
                                m_cat = re.search(
                                    r'"slug":"' + re.escape(slug) + '","category":"([^"]+)"',
                                    d_unesc,
                                )
                                if m_cat:
                                    detail_obj["category"] = m_cat.group(1)
                                m_weight = re.search(
                                    r'"slug":"' + re.escape(slug) + r'".{0,1200}?"weight":(\d+)',
                                    d_unesc,
                                )
                                if m_weight:
                                    detail_obj["weight"] = int(m_weight.group(1))
                        except Exception:
                            pass
                        combined.append(detail_obj)

        for rank, g in enumerate(combined[:limit], 1):
            gid = str(g.get("id") or g.get("slug") or rank)
            slug = str(g.get("slug") or gid)
            title_field = g.get("title")
            if isinstance(title_field, dict):
                title = str(title_field.get("zh") or title_field.get("en") or slug)
            else:
                title = str(title_field or slug)

            desc_raw = g.get("description") or g.get("tagline") or ""
            if isinstance(desc_raw, str) and desc_raw.startswith("$"):
                desc_raw = ""
            entry_url = str(g.get("entry") or "").replace("\\u0026", "&")

            res.top_games.append(
                GameItem(
                    platform="loopit",
                    platform_label=res.platform_label,
                    game_id=gid,
                    title=title,
                    url=f"https://loopit.me/play/game/{slug}",
                    rank=rank,
                    description=str(desc_raw).strip(),
                    category=str(g.get("category") or ""),
                    metrics={
                        "weight": g.get("weight"),
                        "orientation": g.get("orientation"),
                        "inputs": g.get("inputs"),
                    },
                    thumbnail_url=str(g.get("cover") or ""),
                    extra={
                        "slug": slug,
                        "entry_url": entry_url,
                        "mobile_ready": g.get("mobileReady"),
                        "desktop_ready": g.get("desktopReady"),
                    },
                )
            )
        return res
    except Exception as exc:
        res.status = "error"
        res.note = f"{type(exc).__name__}: {exc}"
        return res


# ---------------------------------------------------------------------------
# 5. Google Playground (https://playground.google/)
# ---------------------------------------------------------------------------
def scan_google_playground(limit: int = 10, manual_feed: Optional[List[Dict[str, Any]]] = None) -> PlatformScanResult:
    res = PlatformScanResult(
        platform="google_playground",
        platform_label="Google Playground (playground.google)",
        homepage="https://playground.google/",
        status="restricted",
        note="公开页需要登录 Google 账号后才能加载 Explore 榜单（不绕过登录限制）；如当日无公开新增来源则留白。",
    )
    if manual_feed:
        res.status = "ok"
        res.note = "loaded_from_manual_feed"
        for rank, item in enumerate(manual_feed[:limit], 1):
            res.top_games.append(
                GameItem(
                    platform="google_playground",
                    platform_label=res.platform_label,
                    game_id=str(item.get("id") or slugify(item.get("title", ""), f"pg-{rank}")),
                    title=str(item.get("title") or f"Playground Game {rank}"),
                    url=str(item.get("url") or res.homepage),
                    rank=rank,
                    description=str(item.get("description") or ""),
                    creator=str(item.get("creator") or ""),
                    category=str(item.get("category") or ""),
                    metrics=item.get("metrics") or {},
                )
            )
    return res


# ---------------------------------------------------------------------------
# 6. TapTap 制造 (https://maker.taptap.cn/)
# ---------------------------------------------------------------------------
def scan_taptap_maker(limit: int = 10, manual_feed: Optional[List[Dict[str, Any]]] = None) -> PlatformScanResult:
    res = PlatformScanResult(
        platform="taptap_maker",
        platform_label="TapTap 制造 (maker.taptap.cn)",
        homepage="https://maker.taptap.cn/",
        status="restricted",
        note="maker.taptap.cn 列表接口需登录 (HTTP 401)，taptap.cn 主站开启 WAF 拦截 (HTTP 405)（不绕过鉴权与反爬）；如当日无公开新增来源则留白。",
    )
    if manual_feed:
        res.status = "ok"
        res.note = "loaded_from_manual_feed"
        for rank, item in enumerate(manual_feed[:limit], 1):
            res.top_games.append(
                GameItem(
                    platform="taptap_maker",
                    platform_label=res.platform_label,
                    game_id=str(item.get("id") or slugify(item.get("title", ""), f"taptap-{rank}")),
                    title=str(item.get("title") or f"TapTap Maker Game {rank}"),
                    url=str(item.get("url") or res.homepage),
                    rank=rank,
                    description=str(item.get("description") or ""),
                    creator=str(item.get("creator") or ""),
                    category=str(item.get("category") or ""),
                    metrics=item.get("metrics") or {},
                )
            )
    return res


def _guess_ext_from_url(url: str, asset_type: str = "") -> str:
    parsed = urllib.parse.urlparse(url)
    suffix = Path(parsed.path).suffix.lower()
    if suffix and len(suffix) <= 8 and re.match(r"^\.[a-z0-9]+$", suffix):
        return suffix
    fallback = {
        "audio": ".mp3",
        "image": ".webp",
        "model": ".glb",
        "video": ".mp4",
        "json": ".json",
    }
    return fallback.get((asset_type or "").lower(), ".bin")


def download_astrocade_local_bundle(pkg_dir: Path, code: Optional[str] = None) -> Dict[str, Any]:
    """Download all assets listed in asset_map.json into local-only bundle/ directory."""
    bundle_dir = pkg_dir / "bundle"
    assets_dir = bundle_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    downloaded = 0
    failed = 0
    total_bytes = 0
    local_map: Dict[str, Any] = {}

    if code is not None and code.strip():
        ext = "html" if "<html" in code.lower() or "<!doctype" in code.lower() else "js"
        code_path = bundle_dir / f"game_code.{ext}"
        code_path.write_text(code, encoding="utf-8")
        total_bytes += code_path.stat().st_size

    # Migrate legacy top-level game_code.* into bundle/ if present
    for legacy_name in ("game_code.html", "game_code.js"):
        legacy_file = pkg_dir / legacy_name
        if legacy_file.exists():
            target = bundle_dir / legacy_name
            if not target.exists():
                target.write_bytes(legacy_file.read_bytes())
                total_bytes += target.stat().st_size
            legacy_file.unlink()

    amap_path = pkg_dir / "asset_map.json"
    if amap_path.exists():
        try:
            amap = json.loads(amap_path.read_text(encoding="utf-8"))
        except Exception:
            amap = {}
        if isinstance(amap, dict):
            for idx, (key, entry) in enumerate(amap.items()):
                if idx >= MAX_ASSETS_PER_GAME:
                    break
                if not isinstance(entry, dict):
                    continue
                url = str(entry.get("url") or "").strip()
                if not url.startswith("http"):
                    continue
                atype = str(entry.get("type") or "")
                ext = _guess_ext_from_url(url, atype)
                safe_name = f"{slugify(key, fallback=f'asset_{idx}')}{ext}"
                out_path = assets_dir / safe_name
                if out_path.exists() and out_path.stat().st_size > 0:
                    downloaded += 1
                    total_bytes += out_path.stat().st_size
                    local_map[key] = {
                        **entry,
                        "remote_url": url,
                        "local_path": f"assets/{safe_name}",
                    }
                    continue
                try:
                    st, _, raw = http_get_bytes(url, timeout=15, max_bytes=MAX_ASSET_BYTES)
                    if st == 200 and raw:
                        out_path.write_bytes(raw)
                        downloaded += 1
                        total_bytes += len(raw)
                        local_map[key] = {
                            **entry,
                            "remote_url": url,
                            "local_path": f"assets/{safe_name}",
                        }
                    else:
                        failed += 1
                except Exception:
                    failed += 1

    if local_map:
        (bundle_dir / "asset_map_local.json").write_text(
            json.dumps(local_map, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return {
        "bundle_dir": str(bundle_dir),
        "downloaded_assets": downloaded,
        "failed_assets": failed,
        "total_bytes": total_bytes,
    }


def download_loopit_local_bundle(
    pkg_dir: Path,
    entry_url: str,
    html: Optional[str] = None,
) -> Dict[str, Any]:
    """Download Loopit index.html and its relative JS/CSS/JSON/media assets into local-only bundle/."""
    bundle_dir = pkg_dir / "bundle"
    bundle_dir.mkdir(parents=True, exist_ok=True)

    # Migrate legacy top-level index.html into bundle/ if present
    legacy_html = pkg_dir / "index.html"
    if legacy_html.exists():
        if html is None:
            html = legacy_html.read_text(encoding="utf-8", errors="replace")
        legacy_html.unlink()

    if html is None and entry_url:
        st, _, raw = http_get_bytes(entry_url, timeout=20, max_bytes=MAX_PACKAGE_BYTES)
        if st == 200:
            html = raw.decode("utf-8", errors="replace")

    downloaded = 0
    failed = 0
    total_bytes = 0
    saved_rel_paths: List[str] = []

    if not html:
        return {
            "bundle_dir": str(bundle_dir),
            "downloaded_assets": 0,
            "failed_assets": 1,
            "total_bytes": 0,
        }

    index_path = bundle_dir / "index.html"
    index_path.write_text(html, encoding="utf-8")
    total_bytes += index_path.stat().st_size
    saved_rel_paths.append("index.html")

    # Collect relative asset paths from index.html
    candidates = set(
        re.findall(
            r'(?:src|href)=["\']([^"\'#?]+\.(?:js|mjs|css|json|wasm|png|jpg|jpeg|webp|svg|mp3|ogg|wav|m4a|glb|gltf|atlas|fnt))["\']',
            html,
            re.I,
        )
    )

    queue: List[str] = sorted(
        c for c in candidates if not c.startswith(("http://", "https://", "//", "data:"))
    )
    visited = set()

    while queue and len(visited) < MAX_ASSETS_PER_GAME:
        rel = queue.pop(0).lstrip("/")
        if rel.startswith("./"):
            rel = rel[2:]
        if not rel or ".." in Path(rel).parts or rel in visited:
            continue
        visited.add(rel)

        asset_url = urllib.parse.urljoin(entry_url, rel)
        out_path = bundle_dir / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if out_path.exists() and out_path.stat().st_size > 0:
                raw = out_path.read_bytes()
            else:
                st, _, raw = http_get_bytes(asset_url, timeout=15, max_bytes=MAX_ASSET_BYTES)
                if st != 200 or not raw:
                    failed += 1
                    continue
                out_path.write_bytes(raw)
            downloaded += 1
            total_bytes += len(raw)
            saved_rel_paths.append(rel)

            # Inspect small JSON / JS / CSS for additional relative asset paths
            if out_path.suffix.lower() in (".json", ".js", ".mjs", ".css") and len(raw) <= 2 * 1024 * 1024:
                text = raw.decode("utf-8", errors="ignore")
                nested = re.findall(
                    r'["\']((?:\./)?assets/[^"\'#?\s]{2,120}\.(?:js|css|json|wasm|png|jpg|jpeg|webp|svg|mp3|ogg|wav|m4a|glb|gltf))["\']',
                    text,
                    re.I,
                )
                for n in nested:
                    norm = n[2:] if n.startswith("./") else n
                    if norm not in visited:
                        queue.append(norm)
        except Exception:
            failed += 1

    (bundle_dir / "bundle_manifest.json").write_text(
        json.dumps(
            {
                "entry_url": entry_url,
                "files": saved_rel_paths,
                "downloaded_assets": downloaded,
                "failed_assets": failed,
                "total_bytes": total_bytes,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "bundle_dir": str(bundle_dir),
        "downloaded_assets": downloaded,
        "failed_assets": failed,
        "total_bytes": total_bytes,
    }


# ---------------------------------------------------------------------------
# Public Game Content / Package Extractor
# ---------------------------------------------------------------------------
def extract_game_package(game: GameItem, pkg_dir: Path) -> Dict[str, Any]:
    """Save lightweight remote-link metadata (for Git) and full local bundle/ (gitignored)."""
    pkg_dir.mkdir(parents=True, exist_ok=True)
    artifacts: List[str] = []
    errors: List[str] = []
    bundle_summary: Optional[Dict[str, Any]] = None

    if game.platform == "astrocade":
        cdn_url = game.extra.get("play_context_cdn_url") or game.extra.get("full_context_cdn_url")
        if cdn_url:
            try:
                st, _, raw = http_get_bytes(cdn_url, max_bytes=MAX_PACKAGE_BYTES)
                if st == 200:
                    try:
                        decoded = gzip.decompress(raw).decode("utf-8", errors="replace")
                    except Exception:
                        decoded = raw.decode("utf-8", errors="replace")
                    data = json.loads(decoded)
                    if data.get("game_config") is not None:
                        cfg = data["game_config"]
                        if isinstance(cfg, str):
                            try:
                                cfg = json.loads(cfg)
                            except Exception:
                                pass
                        (pkg_dir / "game_config.json").write_text(
                            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
                        )
                        artifacts.append("game_config.json")
                    if data.get("asset_map") is not None:
                        (pkg_dir / "asset_map.json").write_text(
                            json.dumps(data["asset_map"], ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                        artifacts.append("asset_map.json")
                    if data.get("game_metadata") is not None:
                        (pkg_dir / "game_metadata.json").write_text(
                            json.dumps(data["game_metadata"], ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                        artifacts.append("game_metadata.json")
                    code_str = data.get("game_code") if isinstance(data.get("game_code"), str) else None
                    bundle_summary = download_astrocade_local_bundle(pkg_dir, code=code_str)
                else:
                    errors.append(f"play.json.gz HTTP {st}")
            except Exception as exc:
                errors.append(f"play.json.gz error: {type(exc).__name__}: {exc}")

    elif game.platform == "loopit":
        entry_url = game.extra.get("entry_url")
        if entry_url:
            try:
                st, _, raw = http_get_bytes(entry_url, max_bytes=MAX_PACKAGE_BYTES)
                if st == 200:
                    html = raw.decode("utf-8", errors="replace")
                    refs = sorted(
                        set(re.findall(r'(?:src|href)=["\']([^"\']+\.(?:js|css|json|wasm|png|webp|mp3|ogg|glb))["\']', html))
                    )
                    (pkg_dir / "assets_manifest.json").write_text(
                        json.dumps({"entry_url": entry_url, "referenced_assets": refs}, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    artifacts.append("assets_manifest.json")
                    bundle_summary = download_loopit_local_bundle(pkg_dir, entry_url=entry_url, html=html)
                else:
                    errors.append(f"entry index.html HTTP {st}")
            except Exception as exc:
                errors.append(f"entry download error: {type(exc).__name__}: {exc}")

    elif game.platform == "rosebud":
        api_url = game.extra.get("project_api_url")
        if api_url:
            try:
                st, _, raw = http_get_bytes(api_url, max_bytes=MAX_PACKAGE_BYTES)
                if st == 200:
                    proj = json.loads(raw.decode("utf-8", errors="replace"))
                    if proj.get("description") and not game.description:
                        game.description = str(proj["description"]).strip()
                    if proj.get("creator_username") and not game.creator:
                        game.creator = str(proj["creator_username"])
                    game.metrics["clones"] = proj.get("clones_count")
                    game.metrics["is_remixable"] = proj.get("is_remixable")
                    (pkg_dir / "published_project.json").write_text(
                        json.dumps(proj, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    artifacts.append("published_project.json")

                    rev = proj.get("deployed_revision") or proj.get("published_revision") or {}
                    files = rev.get("files") or []
                    if files:
                        manifest = [
                            {
                                "path": f"{f.get('path', '/').rstrip('/')}/{f.get('name', '')}",
                                "id": f.get("id"),
                                "modified": f.get("modified"),
                            }
                            for f in files
                        ]
                        (pkg_dir / "files_manifest.json").write_text(
                            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
                        )
                        artifacts.append("files_manifest.json")
                else:
                    errors.append(f"published-projects API HTTP {st}")
            except Exception as exc:
                errors.append(f"published-projects API error: {type(exc).__name__}: {exc}")

    elif game.platform == "roblox":
        raw_detail = game.extra.get("raw_detail")
        if raw_detail:
            (pkg_dir / "roblox_game.json").write_text(
                json.dumps(raw_detail, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            artifacts.append("roblox_game.json")

    # Always write unified lightweight metadata & cloning reference README (tracked in Git)
    meta_payload = {
        "platform": game.platform,
        "platform_label": game.platform_label,
        "game_id": game.game_id,
        "title": game.title,
        "url": game.url,
        "rank": game.rank,
        "creator": game.creator,
        "category": game.category,
        "description": game.description,
        "metrics": game.metrics,
        "thumbnail_url": game.thumbnail_url,
        "artifacts": artifacts,
        "local_bundle": bundle_summary,
        "errors": errors,
    }
    (pkg_dir / "meta.json").write_text(
        json.dumps(meta_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    artifacts.append("meta.json")

    metrics_lines = "\n".join(
        f"- **{k}**: `{v}`" for k, v in game.metrics.items() if v is not None
    ) or "- 暂无公开数值指标"
    artifact_lines = "\n".join(f"- `{a}`" for a in artifacts)
    bundle_note = ""
    if bundle_summary:
        mb = round(bundle_summary.get("total_bytes", 0) / (1024 * 1024), 2)
        bundle_note = (
            f"\n## 本地完整道具/源码包（仅存本地，已加入 `.gitignore`）\n\n"
            f"- **本地目录**：`{Path(bundle_summary['bundle_dir']).name}/`\n"
            f"- **已下载素材数**：`{bundle_summary.get('downloaded_assets', 0)}`（失败 `{bundle_summary.get('failed_assets', 0)}`）\n"
            f"- **本地包体积**：`{mb} MB`\n"
        )
    readme = f"""# {game.title}

- **平台**: {game.platform_label}
- **榜单排名**: #{game.rank}
- **创作者**: {game.creator or "未知"}
- **分类/标签**: {game.category or "未标注"}
- **体验链接**: {game.url}

## 玩法简介

{game.description or "（平台未提供文字简介，请结合入口链接与本地完整包分析）"}

## 热度指标

{metrics_lines}

## 远端轻量清单文件

{artifact_lines}
{bundle_note}"""
    if errors:
        readme += "\n## 抓取备注\n\n" + "\n".join(f"- {e}" for e in errors) + "\n"
    (pkg_dir / "README.md").write_text(readme, encoding="utf-8")

    return {"dir": str(pkg_dir), "artifacts": artifacts, "local_bundle": bundle_summary, "errors": errors}
