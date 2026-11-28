import asyncio
import base64
import hashlib
import io
import re
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Union

import aiohttp
from gsuid_core.logger import logger
from gsuid_core.utils.image.convert import convert_img
from PIL import Image

from ..arknightsuid_resource.constants import EXCEL
from ..utils.ark_api import ark_skd_api
from ..utils.database.models import ArknightsBind, ArknightsJpBind, ArknightsUser
from .prts_avatar import get_char_avatar_b64
from .render_cache import get_webp_b64
from .render_utils import render_html
from .activity_images import get_activity_banner

TEMPLATE_PATH = Path(__file__).parent / "templates"

# 职业英文 -> 中文
PROFESSION_EN_TO_CN = {
    "WARRIOR": "近卫",
    "SNIPER": "狙击",
    "TANK": "重装",
    "MEDIC": "医疗",
    "SUPPORT": "辅助",
    "CASTER": "术师",
    "SPECIAL": "特种",
    "PIONEER": "先锋",
    "TOKEN": "召唤物",
    "TRAP": "陷阱",
}

# 阿米娅升变形态（近卫/医疗）：图鉴/名片干员数不计入（森空岛与游戏图鉴口径 267-2=265）
AMIYA_ALT_IDS = {"char_1001_amiya2", "char_1037_amiya3"}

# 蚀刻章图片资源（官方 hycdn 资源站）
MEDAL_ASSET_URL = "https://web.hycdn.cn/arknights/game/assets/medal/{mid}.png"

# 职业中文名列表（对应 PRTS 职业图标文件名：图标_职业_{职业}.png）
PROFESSION_CN_LIST = ["近卫", "狙击", "重装", "医疗", "辅助", "术师", "特种", "先锋"]

# 精英/职业/潜能图标：进程内缓存 name -> data-url
_icon_cache: dict[str, str] = {}

# 最新主线章节兜底值（PRTS 抓取失败时使用；新主线实装后 PRTS 会自动更新）
MAIN_STAGE_FALLBACK = "17-21"
_latest_stage_cache = {"ts": 0.0, "val": None}

_PRTSUA = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    )
}


async def _get_latest_main_stage(session: aiohttp.ClientSession) -> str:
    """从 PRTS 实时抓取最新主线关卡（如 17-21），带 6 小时内存缓存

    桌面版 prts.wiki 对服务器 IP 403（Tengine IP 级反爬），
    改用官方移动域 m.prts.wiki（同一 wiki 数据，与桌面版实测一致）。
    """
    if _latest_stage_cache["val"] and time.time() - _latest_stage_cache["ts"] < 6 * 3600:
        return _latest_stage_cache["val"]
    try:
        async with session.get(
            "https://m.prts.wiki/w/关卡一览/主题曲",
            headers=_PRTSUA,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as r:
            if r.status == 200:
                text = await r.text()
                nums = [(int(a), int(b)) for a, b in re.findall(r"\b(\d{1,2})-(\d{1,2})\b", text)]
                if nums:
                    ch, st = max(nums)
                    val = f"{ch}-{st}"
                    _latest_stage_cache.update(ts=time.time(), val=val)
                    logger.info(f"[XArknightsUID·卡片] 最新主线关卡: {val}")
                    return val
    except Exception as e:
        logger.warning(f"[XArknightsUID·卡片] PRTS 获取最新主线失败: {e}")
    return MAIN_STAGE_FALLBACK


def _fmt_ts(ts: int) -> str:
    if not ts:
        return ""
    try:
        if ts > 10_000_000_000:
            ts = ts // 1000
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    except Exception:
        return ""


async def _get_char_avatar_b64(
    session: aiohttp.ClientSession, char_id: str, name: str | None = None
) -> str:
    """按 charId（+charInfoMap 官方名）从 PRTS 即时下载干员头像原图，转 base64（不落盘）"""
    return await get_char_avatar_b64(char_id, session, name=name)


async def _download_b64(session: aiohttp.ClientSession, url: str) -> str:
    """下载图片转缩放 WebP data URL（走 render_cache 永久磁盘缓存 + 缩图）"""
    return await get_webp_b64(session, url, 220)


async def _get_icon_b64(session: aiohttp.ClientSession, fname: str) -> str:
    """按 PRTS 文件名即时下载图标（media.prts.wiki MD5 直构，进程内缓存，不落盘）"""
    cached = _icon_cache.get(fname)
    if cached is not None:
        return cached
    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    url = f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{urllib.parse.quote(fname)}"
    b64 = await get_webp_b64(session, url, 64)
    _icon_cache[fname] = b64  # 失败也缓存空串，避免反复请求
    return b64


async def _gather_limited(coros: List, limit: int = 12):
    """带并发上限的 gather"""
    sem = asyncio.Semaphore(limit)

    async def _run(c):
        async with sem:
            return await c

    return await asyncio.gather(*[_run(c) for c in coros])


def _get_char_info(char_id: str, char_info_map: Optional[dict] = None) -> dict:
    """取干员名/职业/星级：优先 API charInfoMap（官方中文名），退化 EXCEL"""
    info = {"name": char_id, "profession": "", "rarity": 0}
    cim = char_info_map or {}
    try:
        cd = cim.get(char_id)
        if cd is not None:
            name = getattr(cd, "name", None)
            if name:
                info["name"] = name
            prof = getattr(cd, "profession", None)
            if prof is not None:
                prof_str = prof if isinstance(prof, str) else getattr(prof, "name", None)
                info["profession"] = PROFESSION_EN_TO_CN.get(prof_str or "", "")
            rar = getattr(cd, "rarity", None)
            if rar is not None:
                info["rarity"] = int(rar) + 1
            return info
    except Exception as e:
        logger.warning(f"[XArknightsUID·卡片] charInfoMap 读取干员信息失败 {char_id}: {e}")
    try:
        cd = EXCEL.CHARACTER_TABLE.chars.get(char_id)
        if cd is not None:
            if getattr(cd, "name", None):
                info["name"] = cd.name
            prof = getattr(cd, "profession", None)
            if prof is not None:
                info["profession"] = PROFESSION_EN_TO_CN.get(
                    prof if isinstance(prof, str) else getattr(prof, "name", None), ""
                )
            rar = getattr(cd, "rarity", None)
            if rar is not None and getattr(rar, "value", None) is not None:
                info["rarity"] = int(rar.value) + 1
    except Exception as e:
        logger.warning(f"[XArknightsUID·卡片] EXCEL 读取干员信息失败 {char_id}: {e}")
    return info


async def _build_context(uid: str, session: aiohttp.ClientSession) -> Optional[dict]:
    player_info = await ark_skd_api.get_game_player_info(uid)
    if isinstance(player_info, int):
        logger.warning(f"[XArknightsUID·卡片] 获取玩家信息失败 uid={uid} code={player_info}")
        return None

    status = player_info.status
    cim = player_info.charInfoMap or {}

    # 秘书干员（首页展示的干员）
    secretary = status.secretary
    secretary_info = _get_char_info(secretary.charId, cim)
    secretary_avatar = await _get_char_avatar_b64(
        session, secretary.charId, secretary_info["name"]
    )

    # 干员列表：全部干员（排除阿米娅升变形态），按练度排序
    char_list = [c for c in (player_info.chars or []) if c.charId not in AMIYA_ALT_IDS]
    char_list.sort(key=lambda c: (c.evolvePhase, c.level), reverse=True)

    async def _one_char(c) -> dict:
        cinfo = _get_char_info(c.charId, cim)
        avatar = await _get_char_avatar_b64(session, c.charId, cinfo["name"])
        return {
            "charId": c.charId,
            "name": cinfo["name"],
            "profession": cinfo["profession"],
            "rarity": cinfo["rarity"],
            "avatar": avatar,
            "level": c.level,
            "evolvePhase": c.evolvePhase,
            "potentialRank": c.potentialRank,
            "hasModule": any((getattr(m, "level", 0) or 0) > 0 for m in (getattr(c, "modules", None) or [])),
        }

    chars: List[dict] = await _gather_limited([_one_char(c) for c in char_list], limit=12)

    # 助战干员（格式与干员板块一致）
    async def _one_assist(a) -> dict:
        info = _get_char_info(a.charId, cim)
        avatar = await _get_char_avatar_b64(session, a.charId, info["name"])
        return {
            "charId": a.charId,
            "name": info["name"],
            "profession": info["profession"],
            "rarity": info["rarity"],
            "avatar": avatar,
            "level": a.level,
            "evolvePhase": a.evolvePhase,
            "potentialRank": a.potentialRank,
            "hasModule": any((getattr(m, "level", 0) or 0) > 0 for m in (getattr(a, "modules", None) or [])),
        }

    assists: List[dict] = await _gather_limited(
        [_one_assist(a) for a in (player_info.assistChars or [])], limit=8
    )

    # 蚀刻章（玩家自定义摆放的章，全部渲染；下载失败的保留占位）
    medals: List[dict] = []
    medal_total = 0
    medal = getattr(player_info, "medal", None)
    if medal:
        medal_total = int(getattr(medal, "total", 0) or 0)
        mids = [m.id_ for m in (medal.customMedalLayout or []) if m and m.id_]
        urls = [MEDAL_ASSET_URL.format(mid=mid) for mid in mids]
        b64s = await _gather_limited([_download_b64(session, u) for u in urls], limit=8)
        medals = [{"id": mid, "b64": b64} for mid, b64 in zip(mids, b64s)]

    # 理智：按 lastApAddTime 实时推算（比同步值更准）
    ap = status.ap
    now = int(getattr(player_info, "currentTs", 0) or time.time())
    ap_current = ap.current if ap else 0
    ap_max = ap.max if ap else 0
    if ap and ap_max > 0:
        ap_current = min(ap_max, ap_current + max(0, (now - ap.lastApAddTime) // 360))

    # 家具：status.furnitureCnt 恒为 0，改用基建家具总数（与森空岛一致）
    furniture_cnt = status.furnitureCnt
    try:
        if player_info.building and player_info.building.furniture:
            furniture_cnt = player_info.building.furniture.total
    except Exception as e:
        logger.warning(f"[XArknightsUID·卡片] 读取家具数失败: {e}")

    # 主线进度：API 返回空串表示全通 → 显示"最新主线（全部完成）"，版本随 PRTS 实时更新
    main_stage = status.mainStageProgress or ""
    if not main_stage:
        latest = await _get_latest_main_stage(session)
        main_stage = f"{latest}（全部完成）"

    # 精英/职业/潜能图标（PRTS media CDN，即时下载，进程内缓存）
    elite_icons: dict[str, str] = {}
    for i in range(3):
        b64 = await _get_icon_b64(session, f"精英_{i}_大图.png")
        if b64:
            elite_icons[str(i)] = b64
    prof_icons: dict[str, str] = {}
    for p in PROFESSION_CN_LIST:
        b64 = await _get_icon_b64(session, f"图标_职业_{p}.png")
        if b64:
            prof_icons[p] = b64
    pot_icons: dict[str, str] = {}
    for i in range(1, 6):
        b64 = await _get_icon_b64(session, f"潜能_{i}.png")
        if b64:
            pot_icons[str(i)] = b64

    # 官服 / B服（森空岛绑定渠道）
    channel_name = "官服"
    try:
        cred = await ArknightsUser.get_user_attr_by_uid(uid=uid, attr="cred")
        token = await ArknightsUser.get_user_attr_by_uid(uid=uid, attr="token")
        if cred and token:
            channel_name = await ark_skd_api.get_binding_channel(cred, token) or "官服"
    except Exception as e:
        logger.warning(f"[XArknightsUID·卡片] 获取渠道信息失败: {e}")

    # 游戏数据（森空岛全部数据，图片卡片化：SideStory / 集成战略 / 保全派驻 / 剿灭作战）
    game_data: dict = {}
    ITEM_ASSET_URL = "https://web.hycdn.cn/arknights/game/assets/item/{iid}.png"

    async def _gd_img(url: str) -> str:
        if not url:
            return ""
        return await get_webp_b64(session, url, 360)

    # SideStory 活动：优先 PRTS「活动一览」宣传图，无则用活动掉落物图标作代表图
    act_info_map = player_info.activityInfoMap or {}
    side_story = []
    side_img_urls = []
    for a in (player_info.activity or []):
        ai = act_info_map.get(a.actId)
        done = sum(z.clearedStage for z in (a.zones or []))
        total = sum(z.totalStage for z in (a.zones or []))
        drop = (ai.dropItemIds or []) if ai else []
        banner = await get_activity_banner(session, a.actId, ai.name if ai else "")
        img_url = banner or (ITEM_ASSET_URL.format(iid=drop[0]) if drop else "")
        side_img_urls.append(img_url)
        side_story.append(
            {"name": ai.name if ai else a.actId, "done": done, "total": total, "img": img_url}
        )
    side_imgs = await _gather_limited([_gd_img(u) for u in side_img_urls], limit=10)
    for it, b64 in zip(side_story, side_imgs):
        it["img"] = b64
    game_data["side_story"] = side_story

    # 集成战略
    rg_info_map = player_info.rogueInfoMap or {}
    rogue = []
    for r in (player_info.rogue.records if player_info.rogue else []):
        ri = rg_info_map.get(r.rogueId)
        rogue.append(
            {
                "name": ri.name if ri else r.rogueId,
                "bank": r.bank.current if r.bank else 0,
                "relic": r.relicCnt or 0,
                "img_url": ri.picUrl if ri else "",
            }
        )
    rogue_imgs = await _gather_limited([_gd_img(x["img_url"]) for x in rogue], limit=6)
    for it, b64 in zip(rogue, rogue_imgs):
        it["img"] = b64
    game_data["rogue"] = rogue

    # 保全派驻（tower）
    tw_info_map = player_info.towerInfoMap or {}
    security = []
    for t in (player_info.tower.records if player_info.tower else []):
        ti = tw_info_map.get(t.towerId)
        security.append(
            {
                "name": ti.name if ti else t.towerId,
                "best": t.best or 0,
                "img_url": ti.picUrl if ti else "",
            }
        )
    sec_imgs = await _gather_limited([_gd_img(x["img_url"]) for x in security], limit=8)
    for it, b64 in zip(security, sec_imgs):
        it["img"] = b64
    game_data["security"] = security

    # 剿灭作战（地图预览：torappu.prts.wiki map_preview/{campaignId}.png）
    CAMP_MAP_URL = "https://torappu.prts.wiki/assets/map_preview/{cid}.png"
    cm_info_map = player_info.campaignInfoMap or {}
    annihilation = []
    for c in (player_info.campaign.records if player_info.campaign else []):
        ci = cm_info_map.get(c.campaignId)
        annihilation.append(
            {
                "name": ci.name if ci else c.campaignId,
                "maxKills": c.maxKills or 0,
                "img_url": CAMP_MAP_URL.format(cid=c.campaignId),
            }
        )
    ann_imgs = await _gather_limited([_gd_img(x["img_url"]) for x in annihilation], limit=10)
    for it, b64 in zip(annihilation, ann_imgs):
        it["img"] = b64
    game_data["annihilation"] = annihilation

    # 引航者试炼（API 无独立字段，无数据则不渲染）

    return {
        "name": status.name,
        "uid": status.uid,
        "channelName": channel_name,
        "registerTs": _fmt_ts(status.registerTs),
        "level": status.level,
        "mainStageProgress": main_stage,
        "charCnt": len(chars),
        "skinCnt": status.skinCnt,
        "furnitureCnt": furniture_cnt,
        "furnitureLabel": "家具",
        "apCurrent": ap_current,
        "apMax": ap_max,
        "secretaryName": secretary_info["name"],
        "secretaryAvatar": secretary_avatar,
        "secretaryProfession": secretary_info["profession"],
        "secretaryRarity": secretary_info["rarity"],
        "chars": chars,
        "assists": assists,
        "medals": medals,
        "medalTotal": medal_total,
        "medalLabel": "蚀刻章",
        "eliteIcons": elite_icons,
        "profIcons": prof_icons,
        "potIcons": pot_icons,
        "gameData": game_data,
    }


async def _build_jp_context(raw: dict, session: aiohttp.ClientSession) -> dict:
    """从日服（Yostar JP）raw 数据构建与国服同构的卡片 context

    复用国服 ark_card.html 模板渲染：样式完全一致，仅服务器标记为「日服」。
    日服 syncData 无助战/蚀刻章/活动/肉鸽等增强数据，对应板块为空不渲染。
    """
    user = raw.get("user", {}) or {}
    status = user.get("status", {}) or {}
    troop = user.get("troop", {}) or {}
    skin = user.get("skin", {}) or {}
    social = user.get("social", {}) or {}

    # 干员列表（排除阿米娅升变形态），按练度排序
    chars_raw = list((troop.get("chars") or {}).values())
    char_list = [
        c for c in chars_raw if (c or {}).get("charId") not in AMIYA_ALT_IDS
    ]
    char_list.sort(
        key=lambda c: (
            int((c or {}).get("evolvePhase", 0) or 0),
            int((c or {}).get("level", 0) or 0),
        ),
        reverse=True,
    )

    def _find_char(char_id: str) -> Optional[dict]:
        for c in chars_raw:
            if (c or {}).get("charId") == char_id:
                return c
        return None

    # 秘书干员（首页展示干员）：日服 status.secretary 为 charId
    secretary_char = _find_char(str(status.get("secretary") or ""))
    secretary_name, secretary_avatar = "", ""
    secretary_prof, secretary_rarity = "", 0
    if secretary_char:
        secretary_info = _get_char_info(
            str(secretary_char.get("charId") or ""), None
        )
        secretary_name = secretary_info["name"]
        secretary_prof = secretary_info["profession"]
        secretary_rarity = secretary_info["rarity"]
        secretary_avatar = await _get_char_avatar_b64(
            session,
            str(secretary_char.get("charId") or ""),
            secretary_name,
        )

    # 干员头像网格
    async def _one_char(c: dict) -> dict:
        char_id = str(c.get("charId") or "")
        cinfo = _get_char_info(char_id, None)
        avatar = await _get_char_avatar_b64(session, char_id, cinfo["name"])
        return {
            "charId": char_id,
            "name": cinfo["name"],
            "profession": cinfo["profession"],
            "rarity": cinfo["rarity"],
            "avatar": avatar,
            "level": int(c.get("level", 0) or 0),
            "evolvePhase": int(c.get("evolvePhase", 0) or 0),
            "potentialRank": int(c.get("potentialRank", 0) or 0),
        }

    chars: List[dict] = await _gather_limited(
        [_one_char(c) for c in char_list], limit=12
    )

    # 助战干员（日服 social.assistCharList -> troop.chars 反查 charId，格式与干员板块一致）
    chars_map = troop.get("chars") or {}

    async def _one_assist(a: Optional[dict]) -> Optional[dict]:
        if not a:
            return None
        char = chars_map.get(str(a.get("charInstId") or ""))
        if not char:
            return None
        char_id = str(char.get("charId") or "")
        cinfo = _get_char_info(char_id, None)
        avatar = await _get_char_avatar_b64(session, char_id, cinfo["name"])
        return {
            "charId": char_id,
            "name": cinfo["name"],
            "profession": cinfo["profession"],
            "rarity": cinfo["rarity"],
            "avatar": avatar,
            "level": int(char.get("level", 0) or 0),
            "evolvePhase": int(char.get("evolvePhase", 0) or 0),
            "potentialRank": int(char.get("potentialRank", 0) or 0),
        }

    assist_list = social.get("assistCharList") or []
    assists: List[dict] = [
        a
        for a in await _gather_limited(
            [_one_assist(a) for a in assist_list], limit=8
        )
        if a
    ]

    # 蚀刻章位（日服无蚀刻章接口）：改为显示合成玉数量（freeDiamond），标题「源石」
    medal_total = int(status.get("freeDiamond", 0) or 0)
    medal_label = "源石"

    # 理智：ap 为 lastApAddTime（上次增长）时刻的底值，每 6 分钟恢复 1 点
    ap = int(status.get("ap", 0) or 0)
    ap_max = int(status.get("maxAp", 0) or 0)
    now = int(time.time())
    last_ap = int(status.get("lastApAddTime", 0) or 0)
    if last_ap > 10_000_000_000:
        last_ap //= 1000
    ap_current = ap
    if ap_max > 0 and last_ap > 0:
        ap_current = min(ap_max, ap + max(0, (now - last_ap)) // 360)

    # 皮肤：日服 syncData 的 skin.characterSkins 即已拥有皮肤
    skin_cnt = len((skin.get("characterSkins") or {}))
    # 家具位（日服无家具接口）：显示龙门币，超过 1 万以 xxx.xxw 显示
    gold_val = int(status.get("gold", 0) or 0)
    if gold_val >= 10_000:
        furniture_cnt = f"{gold_val / 10000:.2f}w"
    else:
        furniture_cnt = str(gold_val)

    # 主线进度：main_15-09 -> 15-09
    main_stage = str(status.get("mainStageProgress") or "")
    m = re.search(r"(\d+-\d+)", main_stage)
    if m:
        main_stage = m.group(1)
    elif not main_stage:
        main_stage = "全部完成"

    # 精英/职业/潜能图标（与国服同源 PRTS media）
    elite_icons: dict[str, str] = {}
    for i in range(3):
        b64 = await _get_icon_b64(session, f"精英_{i}_大图.png")
        if b64:
            elite_icons[str(i)] = b64
    prof_icons: dict[str, str] = {}
    for p in PROFESSION_CN_LIST:
        b64 = await _get_icon_b64(session, f"图标_职业_{p}.png")
        if b64:
            prof_icons[p] = b64
    pot_icons: dict[str, str] = {}
    for i in range(1, 6):
        b64 = await _get_icon_b64(session, f"潜能_{i}.png")
        if b64:
            pot_icons[str(i)] = b64

    return {
        "name": str(status.get("nickName") or "未知博士"),
        "uid": str(status.get("uid") or "-"),
        "channelName": "日服",
        "registerTs": _fmt_ts(status.get("registerTs", 0)),
        "level": int(status.get("level", 0) or 0),
        "exp": int(status.get("exp", 0) or 0),
        "mainStageProgress": main_stage,
        "charCnt": len(chars_raw),
        "skinCnt": skin_cnt,
        "furnitureCnt": furniture_cnt,
        "furnitureLabel": "龙门币",
        "apCurrent": ap_current,
        "apMax": ap_max,
        "secretaryName": secretary_name,
        "secretaryAvatar": secretary_avatar,
        "secretaryProfession": secretary_prof,
        "secretaryRarity": secretary_rarity,
        "chars": chars,
        "assists": assists,
        "medals": [],
        "medalTotal": medal_total,
        "medalLabel": medal_label,
        "eliteIcons": elite_icons,
        "profIcons": prof_icons,
        "potIcons": pot_icons,
        "gameData": {},
    }


async def draw_ark_card(user_id: str, bot_id: str) -> Union[bytes, str]:
    """渲染玩家数据卡片：跟随当前服务器

    - 日服为当前（is_current=True），或仅绑定日服（无国服绑定）→ 渲染日服卡片
    - 否则渲染国服当前 UID 的卡片
    """
    jp_bind = await ArknightsJpBind.get_data_by_user(user_id, bot_id)
    cn_uid_list = await ArknightsBind.get_uid_list_by_game(user_id, bot_id)
    jp_is_current = jp_bind is not None and bool(jp_bind.is_current)
    jp_only = jp_bind is not None and not cn_uid_list

    if jp_is_current or jp_only:
        if jp_bind is None or not jp_bind.yostar_uid or not jp_bind.yostar_token:
            return "请先绑定日服账号：发送「ark日服登录 <邮箱>」"
        from ..utils.api.jp.jp_api import fetch_player_raw

        raw = None
        try:
            raw = await fetch_player_raw(jp_bind.yostar_uid, jp_bind.yostar_token)
        except Exception as e:
            logger.warning(f"[XArknightsUID·卡片] 日服拉取玩家数据失败: {e}")

        if raw is not None:
            async with aiohttp.ClientSession() as session:
                context = await _build_jp_context(raw, session)
            img_bytes = await render_html(TEMPLATE_PATH, "ark_card.html", context)
            if not img_bytes:
                return "❌ HTML 渲染失败"
            try:
                return await convert_img(Image.open(io.BytesIO(img_bytes)))
            except Exception as e:
                logger.error(f"[XArknightsUID·卡片] 图片转换失败: {e}")
                return "❌ 图片转换失败"

        # 日服拉取失败：有国服绑定则回退国服，否则报错
        if not cn_uid_list:
            return (
                "❌ 日服数据获取失败（token 可能已失效），"
                "请重新发送「ark日服登录 <邮箱>」登录"
            )
        logger.warning("[XArknightsUID·卡片] 日服拉取失败，回退国服卡片")

    uid_list = cn_uid_list
    if not uid_list:
        return "请先绑定明日方舟UID再来查询哦~"

    uid = uid_list[0]
    logger.info(f"[XArknightsUID·卡片] 查询 UID={uid} (QQ={user_id})")

    async with aiohttp.ClientSession() as session:
        context = await _build_context(uid, session)
    if context is None:
        return "❌ 获取玩家数据失败，请检查登录状态（Cred）是否有效"

    img_bytes = await render_html(TEMPLATE_PATH, "ark_card.html", context)
    if not img_bytes:
        return "❌ HTML 渲染失败"

    try:
        return await convert_img(Image.open(io.BytesIO(img_bytes)))
    except Exception as e:
        logger.error(f"[XArknightsUID·卡片] 图片转换失败: {e}")
        return "❌ 图片转换失败"
