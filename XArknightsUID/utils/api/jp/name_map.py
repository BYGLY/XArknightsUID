"""日文名 → 中文名 / 星级 / charId 映射

数据源：m.prts.wiki「干员一览」页的 filter-data 区块（纯 HTML 属性，无需登录）。
结果落本地 JSON 缓存，7 天刷新一次。
"""
import json
import re
import time
from pathlib import Path

import aiohttp

from gsuid_core.data_store import get_res_path
from gsuid_core.logger import logger

INDEX_URL = "https://m.prts.wiki/w/%E5%B9%B2%E5%91%98%E4%B8%80%E8%A7%88"
CACHE_FILE = get_res_path() / "XArknightsUID" / "ja_name_map.json"
CACHE_TTL = 7 * 86400

_DIV = re.compile(r"<div[^>]*data-zh=\"([^\"]*)\"[^>]*>", re.S)
_FIELD = re.compile(r'data-(zh|ja|rarity|id)="([^"]*)"')


def _parse(html: str) -> dict[str, dict]:
    mapping: dict[str, dict] = {}
    for tag in re.findall(r"<div[^>]*data-ja=\"[^\"]*\"[^>]*>", html):
        f = dict(_FIELD.findall(tag))
        ja, zh = f.get("ja", "").strip(), f.get("zh", "").strip()
        if not ja or not zh:
            continue
        try:
            rarity = int(f.get("rarity", "0") or 0)
        except ValueError:
            rarity = 0
        # PRTS 的 data-rarity 是 0 基（12F=1 表示 2 星），游戏星级要 +1
        mapping[ja] = {"zh": zh, "rarity": rarity + 1 if 0 <= rarity <= 5 else rarity, "id": f.get("id", "")}
    return mapping


def _load_cache() -> dict[str, dict] | None:
    try:
        if CACHE_FILE.exists() and time.time() - CACHE_FILE.stat().st_mtime < CACHE_TTL:
            return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"[XArknightsUID·日服] 读取名称映射缓存失败: {e}")
    return None


async def get_name_map(session: aiohttp.ClientSession | None = None) -> dict[str, dict]:
    cached = _load_cache()
    if cached:
        return cached
    own = session is None
    if own:
        session = aiohttp.ClientSession()
    try:
        async with session.get(INDEX_URL, timeout=aiohttp.ClientTimeout(total=40)) as r:
            html = await r.text()
        mapping = _parse(html)
        if mapping:
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            CACHE_FILE.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
            logger.info(f"[XArknightsUID·日服] 干员名称映射已更新，共 {len(mapping)} 条")
        return mapping
    finally:
        if own:
            await session.close()


async def enrich(records: list[dict]) -> list[dict]:
    """把日文名的记录补上中文名 / 星级 / charId"""
    try:
        mapping = await get_name_map()
    except Exception as e:
        logger.warning(f"[XArknightsUID·日服] 名称映射获取失败，按原始数据渲染: {e}")
        return records
    for r in records:
        info = mapping.get((r.get("charName") or "").strip())
        if not info:
            continue
        r["charName"] = info["zh"]
        if info.get("rarity"):
            r["prts_star"] = info["rarity"]
        # 日服接口本身已给出正确星级，映射只在缺失时兜底
        if not r.get("star") and info.get("rarity"):
            r["star"] = info["rarity"]
        if not r.get("charId") and info.get("id"):
            r["charId"] = info["id"]
    return records


def zh_rarity_map() -> dict[str, int]:
    """中文名 → 星级（来自 PRTS 干员一览，用于校准日服记录的星级）"""
    cached = _load_cache() or {}
    return {v["zh"]: v["rarity"] for v in cached.values() if v.get("zh")}
