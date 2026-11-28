"""SideStory 活动宣传图映射（PRTS「活动一览」→ actId → URL）

实现：
1. 缓存 data/XArknightsUID/activity_images.json 保存「活动一览」页全量 文件名→URL 表（TTL 7 天）
2. 对森空岛活动名模糊匹配（文件名含活动名，banner 特征词优先，去掉标点再兜底一次）
3. 匹配为纯内存字符串操作，actId→URL 进程内二次加速

调用方（draw_ark_card）：
    banner = await get_activity_banner(session, act_id, name)
    为空则回退到活动掉落物图标。
"""
import json
import re
import time
import urllib.parse
from pathlib import Path

import aiohttp
from gsuid_core.logger import logger

PRTS_API = "https://m.prts.wiki/api.php"
CACHE_FILE = Path("/home/admin/gsuid_core/data/XArknightsUID/activity_images.json")
TTL = 7 * 24 * 3600

BANNER_KEYS = (
    "预告公告", "限时活动", "活动预告", "活动开启",
    "主题图", "活动宣传", "贺图", "主视觉", "签到",
)

# 进程内：act_id -> url（"" 表示已确认无图）
_mem: dict[str, str] = {}
# 进程内：文件名 -> url 全量表
_fname_map: dict[str, str] | None = None


def _norm(s: str) -> str:
    """去掉标点/空格，便于名称匹配"""
    return re.sub(r"[\s·:：\-—_（）()【】\[\]「」『』]", "", s)


def _pick(fname_map: dict[str, str], name: str) -> str:
    """在活动一览全量图片里选活动 banner"""
    if not name:
        return ""
    nn = _norm(name)
    best, best_score = "", 0
    for fn, url in fname_map.items():
        hit = name in fn or (nn and nn in _norm(fn))
        if not hit:
            continue
        score = 1
        if any(k in fn for k in BANNER_KEYS):
            score += 10
        if fn.endswith((".png", ".jpg", ".jpeg")):
            score += 1
        if score > best_score:
            best, best_score = url, score
    return best


async def _api_get(session: aiohttp.ClientSession, params: dict) -> dict:
    qs = urllib.parse.urlencode(params)
    async with session.get(PRTS_API + "?" + qs, timeout=30) as r:
        return await r.json()


async def _load_fname_map(session: aiohttp.ClientSession) -> dict[str, str]:
    """拉取活动一览页全部图片 文件名 -> url"""
    data = await _api_get(session, {
        "action": "query", "titles": "活动一览", "prop": "images",
        "format": "json", "imlimit": "500",
    })
    pages = (data.get("query") or {}).get("pages") or {}
    titles = []
    for pid, p in pages.items():
        titles = [i["title"] for i in (p.get("images") or [])]
    if not titles:
        logger.warning("[XArknightsUID·活动图] 活动一览页未取到图片列表")
        return {}

    out: dict[str, str] = {}
    for i in range(0, len(titles), 50):
        batch = titles[i:i + 50]
        d = await _api_get(session, {
            "action": "query", "prop": "imageinfo", "iiprop": "url",
            "format": "json", "titles": "|".join(batch),
        })
        pg = (d.get("query") or {}).get("pages") or {}
        for pid, p in pg.items():
            if "missing" in p or "imageinfo" not in p:
                continue
            name = p["title"].replace("文件:", "").replace("File:", "")
            out[name] = p["imageinfo"][0]["url"]
    return out


async def _ensure_fname_map(session: aiohttp.ClientSession) -> dict[str, str]:
    """加载全量表（缓存 7 天，过期或格式不符则重新拉 API）"""
    global _fname_map
    if _fname_map is not None:
        return _fname_map

    if CACHE_FILE.exists():
        try:
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if (
                time.time() - data.get("ts", 0) < TTL
                and isinstance(data.get("fname_map"), dict)
                and data["fname_map"]
            ):
                _fname_map = data["fname_map"]
                return _fname_map
        except Exception as e:
            logger.warning(f"[XArknightsUID·活动图] 缓存读取失败: {e}")

    _fname_map = await _load_fname_map(session)
    if _fname_map:
        try:
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            CACHE_FILE.write_text(
                json.dumps({"ts": int(time.time()), "fname_map": _fname_map},
                           ensure_ascii=False),
                encoding="utf-8",
            )
            logger.info(f"[XArknightsUID·活动图] 活动一览图片 {len(_fname_map)} 张已缓存")
        except Exception as e:
            logger.warning(f"[XArknightsUID·活动图] 缓存写入失败: {e}")
    return _fname_map


async def _probe_icon(
    session: aiohttp.ClientSession, name: str
) -> str:
    """活动一览页未命中时，探测 PRTS 活动图标「图标 {活动名}.png」"""
    for c in {name, _norm(name)}:
        if not c:
            continue
        title = f"图标 {c}.png"
        try:
            d = await _api_get(session, {
                "action": "query", "titles": "文件:" + title,
                "prop": "imageinfo", "iiprop": "url", "format": "json",
            })
        except Exception as e:
            logger.warning(f"[XArknightsUID·活动图] 图标探测失败 {title}: {e}")
            continue
        pages = (d.get("query") or {}).get("pages") or {}
        for pid, p in pages.items():
            if "missing" in p or "imageinfo" not in p:
                continue
            url = p["imageinfo"][0]["url"]
            # 把该图标并入全量表并写缓存，下次直接命中
            _fname_map[title] = url
            try:
                CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
                CACHE_FILE.write_text(
                    json.dumps({"ts": int(time.time()), "fname_map": _fname_map},
                               ensure_ascii=False),
                    encoding="utf-8",
                )
            except Exception as e:
                logger.warning(f"[XArknightsUID·活动图] 缓存写入失败: {e}")
            return url
    return ""


async def get_activity_banner(
    session: aiohttp.ClientSession, act_id: str, name: str
) -> str:
    """取活动宣传图 URL；无则返回 ""（调用方回退掉落物图标）"""
    if act_id in _mem:
        return _mem[act_id]

    fm = await _ensure_fname_map(session)
    url = _pick(fm, name) if fm else ""

    if not url and name:
        # 活动一览未命中：探测 PRTS 活动图标
        url = await _probe_icon(session, name)

    if not url:
        logger.debug(f"[XArknightsUID·活动图] 未匹配到活动图: {act_id} {name}")
    _mem[act_id] = url
    return url
