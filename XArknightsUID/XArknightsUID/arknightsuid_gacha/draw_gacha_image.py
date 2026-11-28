import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp

from ..arknightsuid_card.prts_avatar import get_char_avatar_b64
from ..arknightsuid_card.render_utils import render_html

TEMPLATE_DIR = Path(__file__).parent / "templates"
TZ_CST = timezone(timedelta(hours=8))
_TABLE: dict | None = None


def _table() -> dict:
    global _TABLE
    if _TABLE is not None:
        return _TABLE
    try:
        from gsuid_core.data_store import get_res_path

        p = get_res_path() / "ArknightsUID" / "resource" / "gamedata" / "character_table.json"
        _TABLE = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        _TABLE = {}
    return _TABLE


def _name_of(char_id: str) -> str:
    return ((_table().get(char_id) or {}).get("name")) or char_id


async def draw_gacha_image(char_get: list[tuple[str, int]], uid: str = "", server: str = "官服") -> bytes | str:
    if len(char_get) != 10:
        return "十连数据异常"

    chars = []
    async with aiohttp.ClientSession() as session:
        for char_id, star in char_get:
            name = _name_of(char_id)
            avatar = ""
            try:
                avatar = await get_char_avatar_b64(char_id, session, name=name)
            except Exception:
                avatar = ""
            chars.append({"name": name, "star": int(star or 0), "avatar": avatar})

    max_star = max(c["star"] for c in chars)
    ctx = {
        "chars": chars,
        "max_star": max_star,
        "six": sum(1 for c in chars if c["star"] >= 6),
        "uid": uid,
        "server": server,
        "generated": datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M"),
    }
    img = await render_html(TEMPLATE_DIR, "gacha_ten.html", ctx)
    return img if img else "渲染失败，请稍后再试"
