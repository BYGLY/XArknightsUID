"""PRTS wiki 干员头像在线获取（即时下载，不落盘）

- 头像 URL 构造：charInfoMap 官方中文名 直构 MediaWiki MD5 hash 路径
  https://media.prts.wiki/{md5[0]}/{md5[:2]}/头像_{干员名}.png
  （PRTS 桌面站 prts.wiki 对服务器 IP 403 反爬；media.prts.wiki 为桌面版同款图片 CDN，不受限）
- 中文名缺失/404 兜底：抓取 https://m.prts.wiki/w/干员一览 的 #filter-data 构建映射
  （m.prts.wiki 为 PRTS 官方移动域，同一 wiki 数据，服务器可达；内存缓存 6h）
- 下载结果 base64 内存缓存 10 分钟
"""
import asyncio
import base64
import hashlib
import html as html_mod
import re
import time
import urllib.parse

import aiohttp
from gsuid_core.logger import logger

from .render_cache import get_webp_b64

# 桌面版 prts.wiki 对服务器 IP 403（Tengine IP 级反爬），改用官方移动域 m.prts.wiki 作页面兜底源
PRTS_INDEX_URL = "https://m.prts.wiki/w/干员一览"
PRTS_MEDIA = "https://media.prts.wiki"

_UA_DESKTOP = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}
_UA_MOBILE = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    )
}

_TIMEOUT = aiohttp.ClientTimeout(total=20)

# charId -> 干员中文名（含形态括号，如 阿米娅(医疗)）
_char_map: dict[str, str] = {}
_char_map_ts = 0.0
_CHAR_MAP_TTL = 6 * 3600

# charId -> (base64, ts)
_b64_cache: dict[str, tuple[str, float]] = {}
_B64_TTL = 10 * 60


async def _fetch_bytes(
    session: aiohttp.ClientSession, url: str, headers: dict | None = None
) -> bytes | None:
    try:
        async with session.get(url, headers=headers or _UA_DESKTOP, timeout=_TIMEOUT) as resp:
            if resp.status != 200:
                return None
            return await resp.read()
    except Exception as e:
        logger.warning(f"[XArknightsUID·PRTS] 下载失败 {url}: {e}")
        return None


async def _load_char_map(session: aiohttp.ClientSession) -> dict[str, str]:
    """抓取干员一览页面 #filter-data，构建 charId -> 中文名 映射（内存缓存 6h）"""
    global _char_map, _char_map_ts
    now = time.time()
    if _char_map and now - _char_map_ts < _CHAR_MAP_TTL:
        return _char_map

    html = await _fetch_bytes(session, PRTS_INDEX_URL, _UA_MOBILE)
    if not html:
        logger.warning("[XArknightsUID·PRTS] 干员一览页获取失败，使用旧映射")
        return _char_map

    text = html.decode("utf-8", errors="ignore")
    mapping: dict[str, str] = {}
    for tag in re.findall(r'<div\b[^>]*data-char-id="[^"]+"[^>]*>', text):
        cid = re.search(r'data-char-id="([^"]+)"', tag)
        zh = re.search(r'data-zh="([^"]*)"', tag)
        if cid and zh and zh.group(1):
            mapping[html_mod.unescape(cid.group(1))] = html_mod.unescape(zh.group(1))

    if mapping:
        _char_map = mapping
        _char_map_ts = now
        logger.info(f"[XArknightsUID·PRTS] 干员映射加载成功: {len(mapping)} 人")
    else:
        logger.warning("[XArknightsUID·PRTS] 干员一览解析失败，使用旧映射")
    return _char_map


def avatar_url(zh_name: str) -> str:
    """PRTS 头像原图 URL（MediaWiki MD5 hash 路径）"""
    fname = f"头像_{zh_name}.png"
    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    return f"{PRTS_MEDIA}/{md5[0]}/{md5[:2]}/{urllib.parse.quote(fname)}"


async def get_char_avatar_b64(
    char_id: str,
    session: aiohttp.ClientSession | None = None,
    name: str | None = None,
) -> str:
    """PRTS 头像（磁盘永久缓存 + 进程内缓存 10 分钟）

    - name（charInfoMap 官方中文名）优先直构 media URL，无需抓任何页面
    - 404/失败时兜底查干员一览映射（m.prts.wiki）再试一次
    - 首次下载后永久落盘，之后直接读本地缓存
    """
    cached = _b64_cache.get(char_id)
    if cached and time.time() - cached[1] < _B64_TTL:
        return cached[0]

    own_session = session is None
    if own_session:
        session = aiohttp.ClientSession()
    try:
        tried_names: list[str] = []
        if name:
            tried_names.append(name)

        # 第一优先：charInfoMap 官方中文名 直构（命中率实测 100%）
        if tried_names:
            b64 = await get_webp_b64(session, avatar_url(tried_names[0]), 120)
            if b64:
                _b64_cache[char_id] = (b64, time.time())
                return b64

        # 兜底：干员一览映射（m.prts.wiki，服务器可达）
        cmap = await _load_char_map(session)
        zh = cmap.get(char_id)
        if not zh:
            logger.warning(f"[XArknightsUID·PRTS] 未找到干员 {char_id} 的中文名")
            return ""
        b64 = await get_webp_b64(session, avatar_url(zh), 120)
        if not b64:
            logger.warning(f"[XArknightsUID·PRTS] 头像下载失败 {char_id}({zh})")
            return ""
        _b64_cache[char_id] = (b64, time.time())
        return b64
    finally:
        if own_session:
            await session.close()
