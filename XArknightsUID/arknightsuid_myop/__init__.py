"""ark我的 <干员>：当前账号该干员的练度详情。"""
import json
import time
from pathlib import Path
from urllib.parse import quote

import httpx
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.prts_avatar import get_char_avatar_b64
from ..arknightsuid_card.render_utils import render_html
from ..utils.ark_api import ark_skd_api
from ..utils.database.models import ArknightsBind, ArknightsUser
from ..utils.error_reply import UID_HINT
from ..utils.fuzzy import announce, match, send_choices

sv_ark_myop = SV("ark我的", priority=5)
TEMPLATE_DIR = Path(__file__).parent / "templates"
API = "https://m.prts.wiki/api.php"
PROF_CN = {
    "PIONEER": "先锋", "WARRIOR": "近卫", "TANK": "重装", "SNIPER": "狙击",
    "CASTER": "术士", "MEDIC": "医疗", "SUPPORT": "辅助", "SPECIAL": "特种",
}
_CACHE: dict[str, dict] = {}


def _load(name: str) -> dict:
    if name in _CACHE:
        return _CACHE[name]
    try:
        from gsuid_core.data_store import get_res_path

        p = get_res_path() / "ArknightsUID" / "resource" / "gamedata" / name
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"[XArknightsUID·我的] 读取 {name} 失败: {e}")
        data = {}
    _CACHE[name] = data
    return data


def _prts_file_url(fname: str) -> str:
    """PRTS 文件直链（按 md5 分桶规则拼接）"""
    import hashlib
    from urllib.parse import quote

    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    return f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{quote(fname)}"



def _char_names() -> list[str]:
    import json

    from gsuid_core.data_store import get_res_path

    try:
        p = get_res_path() / "ArknightsUID" / "resource" / "gamedata" / "character_table.json"
        tab = json.loads(p.read_text(encoding="utf-8"))
        return [v["name"] for v in tab.values() if v.get("name") and v.get("profession") not in ("TOKEN", "TRAP", None)]
    except Exception:
        return []


async def _prts_images(files: list[str]) -> dict[str, str]:
    """批量取 PRTS 文件直链：File:xxx.png -> url"""
    if not files:
        return {}
    titles = "|".join(f"File:{f}" for f in files)
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0 XArknightsUID"}) as c:
            r = await c.get(API, params={
                "action": "query", "titles": titles, "prop": "imageinfo",
                "iiprop": "url", "format": "json", "formatversion": "2",
            })
            data = r.json()
    except Exception as e:
        logger.warning(f"[XArknightsUID·我的] PRTS 图片查询失败: {e}")
        return {}
    out = {}
    for p in (data.get("query") or {}).get("pages") or []:
        # API 会把 File:xxx / 文件:xxx 归一化，并把下划线换成空格，这里还原成原始名
        title = (p.get("title") or "")
        for pre in ("File:", "文件:", "文件："):
            if title.startswith(pre):
                title = title[len(pre):]
        title = title.replace(" ", "_")
        info = (p.get("imageinfo") or [{}])[0]
        if info.get("url"):
            out[title] = info["url"]
    return out


def _find_char(name: str) -> tuple[str, dict] | tuple[None, None]:
    tab = _load("character_table.json")
    exact = [(cid, v) for cid, v in tab.items() if v.get("name") == name]
    if not exact:
        exact = [(cid, v) for cid, v in tab.items() if name in (v.get("name") or "")]
    if len(exact) != 1:
        return (exact[0][0], exact[0][1]) if exact else (None, None)
    return exact[0]


async def build_myop(uid: str, player_info, name: str, server: str, nick: str):
    cid, meta = _find_char(name)
    if not cid:
        return f"没有找到干员「{name}」，请检查名称"

    star = int(meta.get("rarity", 0)) + 1
    prof = PROF_CN.get(meta.get("profession") or "", meta.get("profession") or "")
    sub_id = meta.get("subProfessionId") or ""
    sub_cn = ((_load("uniequip_table.json").get("subProfDict") or {}).get(sub_id) or {}).get("subProfessionName") or ""

    mine = None
    for c in (player_info.chars or []):
        if c.charId == cid:
            mine = c
            break
    if mine is None:
        return f"你的账号还没有「{meta.get('name')}」"

    # 技能
    skill_tab = _load("skill_table.json")
    skills = []
    for sk in (mine.skills or []):
        info = skill_tab.get(sk.id_) or {}
        levels = info.get("levels") or []
        skills.append({
            "name": (levels[0].get("name") if levels else "") or sk.id_,
            "level": sk.specializeLevel,
            "icon_id": info.get("iconId") or "",
        })

    # 模组
    equip_tab = (_load("uniequip_table.json").get("equipDict") or {})
    equips = []
    for eq in (mine.equip or []):
        if (getattr(eq, "locked", False) or (getattr(eq, "level", 0) or 0) <= 0):
            continue
        info = equip_tab.get(eq.id_) or {}
        eq_name = info.get("uniEquipName") or eq.id_
        equips.append({
            "name": eq_name,
            "level": eq.level,
            "icon": _prts_file_url(f"模组_{eq_name}.png"),
        })

    # PRTS 图片：立绘 + 技能图标
    files = [f"立绘_{meta.get('name')}_2.png", f"立绘_{meta.get('name')}_1.png"]
    files += [f"技能_{s['name']}.png" for s in skills if s["name"]]
    urls = await _prts_images(files)

    art = urls.get(f"立绘_{meta.get('name')}_2.png") or urls.get(f"立绘_{meta.get('name')}_1.png") or ""
    for s in skills:
        s["icon"] = urls.get(f"技能_{s['name']}.png", "")
        if not s["icon"] and s["icon_id"]:
            s["icon"] = f"https://media.prts.wiki/{quote(s['icon_id'])}"

    ctx = {
        "name": meta.get("name") or name,
        "star": star,
        "prof": prof,
        "prof_icon": _prts_file_url(f"图标_职业_{prof}.png") if prof else "",
        "sub": sub_cn,
        "art": art,
        "avatar": await get_char_avatar_b64(cid, None, meta.get("name")),
        "uid": uid,
        "nick": nick,
        "server": server,
        "level": mine.level,
        "phase": mine.evolvePhase,
        "potential": mine.potentialRank + 1,
        "favor": mine.favorPercent,
        "skills": skills[:3],
        "equips": equips,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "myop_card.html", ctx)


@sv_ark_myop.on_command(("我的",))
async def send_myop(bot: Bot, ev: Event):
    name = (ev.text or "").strip()
    if not name:
        return await bot.send("用法：ark我的 <干员名>，例如 ark我的 能天使")
    raw_name = name
    res0 = await match(ev, name, "myop", _char_names(), "选择干员")
    if res0 is None:
        return
    if isinstance(res0, (bytes, bytearray)):
        return await send_choices(bot, res0, name)
    name = res0

    await announce(bot, raw_name, name)

    uid = await ArknightsBind.get_uid_by_game(ev.user_id, ev.bot_id)
    if not uid:
        return await bot.send(UID_HINT)

    info = await ark_skd_api.get_game_player_info(uid)
    if isinstance(info, int):
        return await bot.send("获取数据失败，请稍后再试（若持续失败请重新登录）")

    server = "官服"
    try:
        cred = await ArknightsUser.get_user_attr_by_uid(uid, "cred")
        token = await ArknightsUser.get_user_attr_by_uid(uid, "token")
        if cred and token:
            server = await ark_skd_api.get_binding_channel(cred, token) or "官服"
    except Exception:
        pass

    res = await build_myop(uid, info, name, server, getattr(info, "name", ""))
    if isinstance(res, str):
        return await bot.send(res)
    await bot.send(res)
