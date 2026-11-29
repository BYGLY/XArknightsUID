"""ark练度：干员收集、精英化、职业分布、皮肤与最练度干员一览。"""
import json
import time
from pathlib import Path

import aiohttp
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.prts_avatar import get_char_avatar_b64
from ..arknightsuid_card.render_utils import render_html
from ..utils.ark_api import ark_skd_api
from ..utils.database.models import ArknightsBind, ArknightsUser
from ..utils.error_reply import UID_HINT
from ..utils.xark_db import backend, get_by_uid

sv_ark_level = SV("ark练度", priority=5)

TEMPLATE_DIR = Path(__file__).parent / "templates"
PROF_CN = {
    "PIONEER": "先锋", "WARRIOR": "近卫", "TANK": "重装", "SNIPER": "狙击",
    "CASTER": "术士", "MEDIC": "医疗", "SUPPORT": "辅助", "SPECIAL": "特种",
}
PROF_ORDER = ["PIONEER", "WARRIOR", "TANK", "SNIPER", "CASTER", "MEDIC", "SUPPORT", "SPECIAL"]
# 各星级满级等级（精二上限）
MAX_LEVEL = {6: 90, 5: 80, 4: 70, 3: 55, 2: 30, 1: 30}
_CACHE: dict[str, dict] = {}


def _game_data_path(name: str) -> Path:
    from gsuid_core.data_store import get_res_path

    return get_res_path() / "ArknightsUID" / "resource" / "gamedata" / name


def _load(name: str) -> dict:
    if name in _CACHE:
        return _CACHE[name]
    try:
        data = json.loads(_game_data_path(name).read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"[XArknightsUID·练度] 读取 {name} 失败: {e}")
        data = {}
    _CACHE[name] = data
    return data


async def build_level(uid: str, player_info, channel: str, nick: str) -> bytes | str:
    chars_tab = _load("character_table.json")
    skin_tab = _load("skin_table.json").get("charSkins") or {}

    def star_of(cid: str) -> int:
        return int((chars_tab.get(cid) or {}).get("rarity", 0)) + 1

    def name_of(cid: str) -> str:
        return ((chars_tab.get(cid) or {}).get("name")) or cid

    chars = [c for c in (player_info.chars or []) if (chars_tab.get(c.charId) or {}).get("profession") in PROF_CN]
    owned_ids = {c.charId for c in chars}

    total_chars = sum(1 for v in chars_tab.values() if v.get("profession") in PROF_CN)
    total_skins = sum(1 for v in skin_tab.values() if ((v.get("displaySkin") or {}).get("skinName")))

    def is_max(c) -> bool:
        st = star_of(c.charId)
        return c.evolvePhase >= 2 and c.level >= MAX_LEVEL.get(st, 90) if st >= 3 else (
            c.level >= MAX_LEVEL.get(st, 30) and c.evolvePhase >= 1
        )

    max_cnt = sum(1 for c in chars if is_max(c))
    e2_cnt = sum(1 for c in chars if c.evolvePhase >= 2)
    e1_cnt = sum(1 for c in chars if c.evolvePhase >= 1)

    prof_stats = []
    for p in PROF_ORDER:
        sub = [c for c in chars if (chars_tab.get(c.charId) or {}).get("profession") == p]
        prof_stats.append({
            "key": p,
            "name": PROF_CN[p],
            "total": len(sub),
            "maxed": sum(1 for c in sub if is_max(c)),
            "e2": sum(1 for c in sub if c.evolvePhase >= 2),
            "e1": sum(1 for c in sub if c.evolvePhase >= 1),
        })
    prof_bar = sorted(prof_stats, key=lambda x: x["total"], reverse=True)
    max_total = max([x["total"] for x in prof_stats] or [1]) or 1
    for x in prof_stats:
        x["pct"] = round(x["total"] / max_total * 100, 1)
        x["share"] = round(x["total"] / max(len(chars), 1) * 100, 1)

    # 最近获得的 5 个皮肤
    skins = sorted((player_info.skins or []), key=lambda s: s.ts or 0, reverse=True)[:5]
    async with aiohttp.ClientSession() as session:
        recent_skins = []
        for sk in skins:
            info = skin_tab.get(sk.id_) or {}
            # 皮肤表未收录的新皮肤：从 id 前缀推断干员
            cid = info.get("charId") or (sk.id_.split("@")[0] if "@" in sk.id_ else "")
            ds = info.get("displaySkin") or {}
            recent_skins.append({
                "char": name_of(cid) if cid else "未知干员",
                "skin": ds.get("skinName") or ds.get("modelName") or ds.get("skinGroupName") or "新时装",
                "avatar": await get_char_avatar_b64(cid, session, name_of(cid)) if cid else "",
                "time": time.strftime("%m-%d", time.localtime(sk.ts)) if sk.ts else "",
            })

        top = sorted(chars, key=lambda c: (c.evolvePhase, c.level, star_of(c.charId)), reverse=True)[:5]
        tops = []
        for c in top:
            tops.append({
                "name": name_of(c.charId),
                "rarity": star_of(c.charId),
                "level": c.level,
                "phase": c.evolvePhase,
                "avatar": await get_char_avatar_b64(c.charId, session, name_of(c.charId)),
            })

    avatar_url = ""
    try:
        avatar_url = ((player_info.status.avatar.url) if player_info.status and player_info.status.avatar else "") or ""
    except Exception:
        avatar_url = ""
    player_level = int(getattr(player_info.status, "level", 0) or 0) if getattr(player_info, "status", None) else 0

    ctx = {
        "uid": uid,
        "avatar_url": avatar_url,
        "player_level": player_level,
        "nick": nick,
        "server": channel,
        "owned": len(chars),
        "total_chars": total_chars,
        "collect": round(len(chars) / max(total_chars, 1) * 100, 1),
        "skins": len(player_info.skins or []),
        "total_skins": total_skins,
        "skin_collect": round(len(player_info.skins or []) / max(total_skins, 1) * 100, 1),
        "max_cnt": max_cnt,
        "e2_cnt": e2_cnt,
        "e1_cnt": e1_cnt,
        "max_pct": round(max_cnt / max(len(chars), 1) * 100, 1),
        "e2_pct": round(e2_cnt / max(len(chars), 1) * 100, 1),
        "e1_pct": round(e1_cnt / max(len(chars), 1) * 100, 1),
        "profs": prof_stats,
        "prof_bar": prof_bar,
        "skins_recent": recent_skins,
        "tops": tops,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "level_card.html", ctx)


@sv_ark_level.on_command(("练度",))
async def send_level_card(bot: Bot, ev: Event):
    uid = await ArknightsBind.get_uid_by_game(ev.user_id, ev.bot_id)
    if not uid:
        return await bot.send(UID_HINT)
    if backend() == "own" and not get_by_uid(uid):
        return await bot.send(UID_HINT)

    player_info = await ark_skd_api.get_game_player_info(uid)
    if isinstance(player_info, int):
        return await bot.send("获取数据失败，请稍后再试（若持续失败请重新登录）")

    nick = getattr(player_info, "name", "") or ""
    channel = "官服"
    try:
        cred = await ArknightsUser.get_user_attr_by_uid(uid, "cred")
        token = await ArknightsUser.get_user_attr_by_uid(uid, "token")
        if cred and token:
            channel = await ark_skd_api.get_binding_channel(cred, token) or "官服"
    except Exception:
        pass

    img = await build_level(uid, player_info, channel, nick)
    if isinstance(img, str):
        return await bot.send(img)
    await bot.send(img)
