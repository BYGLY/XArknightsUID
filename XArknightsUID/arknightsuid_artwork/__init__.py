"""ark立绘 <干员>：从 PRTS 拉取该干员全部立绘（精英0 / 精英2 / 所有皮肤），原图发送。

数据源：m.prts.wiki 的 MediaWiki API
  action=query&list=allimages&aiprefix=立绘_<干员>
"""
import httpx

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.fuzzy import announce, match, send_choices

sv_artwork = SV("ark立绘", priority=3)

API = "https://m.prts.wiki/api.php"
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}


def _sort_key(name: str) -> tuple:
    """_1 < _2 < _skin1 < _skin2，保证精英0 → 精英2 → 皮肤的顺序"""
    tail = name.rsplit("_", 1)[-1].replace(".png", "")
    if tail.isdigit():
        return (0, int(tail))
    if tail.startswith("skin") and tail[4:].isdigit():
        return (1, int(tail[4:]))
    return (2, tail)


async def fetch_artworks(name: str) -> list[tuple[str, str]]:
    async with httpx.AsyncClient(timeout=30, headers=UA, follow_redirects=True) as client:
        resp = await client.get(
            API,
            params={
                "action": "query",
                "list": "allimages",
                "aiprefix": f"立绘_{name}",
                "ailimit": "50",
                "format": "json",
                "formatversion": "2",
            },
        )
        resp.raise_for_status()
        data = resp.json()
    images = (data.get("query") or {}).get("allimages") or []
    result = [(i["name"], i["url"]) for i in images if i.get("name", "").startswith(f"立绘_{name}_")]
    result.sort(key=lambda x: _sort_key(x[0]))
    return result


def _char_names() -> list[str]:
    import json

    from gsuid_core.data_store import get_res_path

    try:
        p = get_res_path() / "ArknightsUID" / "resource" / "gamedata" / "character_table.json"
        tab = json.loads(p.read_text(encoding="utf-8"))
        return [v["name"] for v in tab.values() if v.get("name") and v.get("profession") not in ("TOKEN", "TRAP", None)]
    except Exception:
        return []


@sv_artwork.on_prefix("立绘")


async def send_artwork(bot: Bot, ev: Event):
    name = (ev.text or "").strip()
    if name:
        raw_name = name
        res = await match(ev, name, "artwork", _char_names(), "选择干员")
        if res is None:
            return
        if isinstance(res, (bytes, bytearray)):
            return await send_choices(bot, res, name)
        name = res

        await announce(bot, raw_name, name)
    if not name:
        return await bot.send("用法：ark立绘 <干员名>\n例：ark立绘 能天使")

    await bot.logger.info(f"[XArknightsUID·立绘] 查询 {name}")
    try:
        items = await fetch_artworks(name)
    except Exception as e:
        logger.error(f"[XArknightsUID·立绘] 查询失败: {e}")
        return await bot.send(f"查询失败：{e}")

    if not items:
        return await bot.send(f"没有找到「{name}」的立绘\n请确认干员名与 PRTS 一致（如：能天使、凯尔希）")

    await bot.send(f"「{name}」共 {len(items)} 张立绘，开始发送原图…")
    async with httpx.AsyncClient(timeout=120, headers=UA, follow_redirects=True) as client:
        for fname, url in items:
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                await bot.send(resp.content)
                await bot.logger.info(f"[XArknightsUID·立绘] 已发送 {fname} ({len(resp.content)}B)")
            except Exception as e:
                logger.warning(f"[XArknightsUID·立绘] {fname} 发送失败: {e}")
    return None
