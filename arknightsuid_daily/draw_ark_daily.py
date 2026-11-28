"""XArknightsUID · ark每日 渲染（复刻 EndUID end_daily 结构，数据改为明日方舟）

数据源：森空岛 player_info
- 理智        status.ap
- 公开招募    recruit（4 槽）
- 剿灭作战    campaign.reward / records
- 每日任务    routine.daily
- 每周任务    routine.weekly
- 保全派驻    tower.reward（数据增补仪/增补条）/ records.best
- 基建        building（无人机 labor / 宿舍 dormitories / 贸易 tradings / 制造 manufactures / 疲劳 tiredChars / 线索 meeting.clue）
- 官服/B服    get_binding_channel（森空岛 binding API）
"""
import io
import json
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Tuple

import aiohttp
from PIL import Image
from jinja2 import Environment, FileSystemLoader

from gsuid_core.models import Event
from gsuid_core.logger import logger
from gsuid_core.utils.image.convert import convert_img

from ..utils.ark_api import ark_skd_api
from ..utils.database.models import ArknightsBind, ArknightsJpBind, ArknightsUser
from ..arknightsuid_card.render_utils import render_html
from ..arknightsuid_card.render_cache import get_webp_b64
from ..arknightsuid_card.prts_avatar import get_char_avatar_b64
from ..utils.api.jp.jp_api import calc_current_ap, fetch_player_raw

TEMPLATE_PATH = Path(__file__).parent / "templates"

TZ_CST = timezone(timedelta(hours=8))

URGENT_COLOR = "#ff4d4f"
COLOR_YELLOW = "#FFCB3B"
COLOR_ORANGE = "#FF9800"
COLOR_GREEN = "#52C41A"
COLOR_BLUE = "#4D9CFF"

# 明日方舟官方 Logo（PRTS 透明 SVG）
LOGO_URL = "https://media.prts.wiki/b/bf/Logo_%E6%98%8E%E6%97%A5%E6%96%B9%E8%88%9F.svg"
_logo_cache: Optional[str] = None

# PRTS wiki 图标（MediaWiki imageinfo 解析真实 URL，进程内缓存）
ICON_FILES = {
    "sanity": "图标_理智.png",
    "recruit": "图标_招聘许可.png",
    "campaign": "图标_剿灭击溃.png",
    "daily": "任务_印章.png",
    "weekly": "任务_印章_白.png",
    "tower": "图标_保全派驻_交战荒野.png",
    "item_h": "道具_带框_数据增补仪.png",
    "item_l": "道具_带框_数据增补条.png",
    "drone": "无人机协助.png",
    "rest": "图标_家具零件.png",
    "order": "图标_龙门币.png",
    "manufacture": "图标_制式器械零件.png",
    "clue": "共享终端_线索_10.png",
}
_icon_urls: dict[str, str] = {}
_M_PRTS_API = "https://m.prts.wiki/api.php"


def _safe_int(value, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def _fmt_recovery(
    max_ts: int,
    current_ts: int,
    stamina_cur: int,
    stamina_total: int,
) -> Tuple[str, bool]:
    """理智恢复时间文案（与 EndUID 一致）"""
    if stamina_total and stamina_cur >= stamina_total:
        return "已回满", True

    if max_ts <= 0:
        return "未在恢复", False

    now_ts = current_ts if current_ts > 0 else int(time.time())
    delta = max_ts - now_ts
    if delta <= 0:
        return "已回满", True

    urgent = delta < 4 * 3600
    target_time = datetime.fromtimestamp(max_ts)
    now_date = datetime.fromtimestamp(now_ts).date()
    tomorrow = now_date + timedelta(days=1)

    if target_time.date() == now_date:
        text = "今天 " + target_time.strftime("%H:%M")
    elif target_time.date() == tomorrow:
        text = "明天 " + target_time.strftime("%H:%M")
    else:
        text = target_time.strftime("%m.%d %H:%M")

    return text, urgent


def _fmt_hhmm(ts: int) -> str:
    """时间戳 -> 今天/明天 HH:MM（固定北京时间 UTC+8）"""
    try:
        if not ts:
            return ""
        target = datetime.fromtimestamp(ts, tz=TZ_CST)
        now = datetime.fromtimestamp(time.time(), tz=TZ_CST)
        if target.date() == now.date():
            return "今天 " + target.strftime("%H:%M")
        if target.date() == (now + timedelta(days=1)).date():
            return "明天 " + target.strftime("%H:%M")
        return target.strftime("%m.%d %H:%M")
    except Exception:
        return ""


def _fmt_md(ts: int) -> str:
    """时间戳 -> MM-DD"""
    try:
        if not ts:
            return ""
        return datetime.fromtimestamp(ts).strftime("%m-%d")
    except Exception:
        return ""


async def _get_logo_b64(session: aiohttp.ClientSession) -> str:
    """明日方舟 Logo（进程内缓存 data URL）"""
    global _logo_cache
    if _logo_cache:
        return _logo_cache
    try:
        async with session.get(
            LOGO_URL,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
                )
            },
            timeout=aiohttp.ClientTimeout(total=20),
        ) as r:
            if r.status == 200:
                data = await r.read()
                import base64

                _logo_cache = "data:image/svg+xml;base64," + base64.b64encode(data).decode()
                return _logo_cache
    except Exception as e:
        logger.warning(f"[XArknightsUID·每日] Logo 下载失败: {e}")
    return ""


async def _resolve_icon_url(session: aiohttp.ClientSession, fname: str) -> str:
    """通过 PRTS imageinfo API 解析图标真实 URL（进程内缓存）"""
    global _icon_urls
    cached = _icon_urls.get(fname)
    if cached is not None:
        return cached
    try:
        url = f"{_M_PRTS_API}?action=query&titles=File:{urllib.parse.quote(fname)}&prop=imageinfo&iiprop=url&format=json"
        async with session.get(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
                )
            },
            timeout=aiohttp.ClientTimeout(total=15),
        ) as r:
            if r.status == 200:
                data = json.loads(await r.text())
                pages = (data.get("query") or {}).get("pages") or {}
                for p in pages.values():
                    ii = (p.get("imageinfo") or [None])[0]
                    if ii and ii.get("url"):
                        _icon_urls[fname] = ii["url"]
                        return ii["url"]
    except Exception as e:
        logger.warning(f"[XArknightsUID·每日] 图标 URL 解析失败 {fname}: {e}")
    _icon_urls[fname] = ""
    return ""


async def _get_icons_b64(session: aiohttp.ClientSession) -> dict[str, str]:
    """批量下载 14 个 wiki 图标 -> webp data URL（进程内缓存 + 磁盘缓存）"""
    out: dict[str, str] = {}
    for key, fname in ICON_FILES.items():
        url = await _resolve_icon_url(session, fname)
        if url:
            b64 = await get_webp_b64(session, url, 96)
            if b64:
                out[key] = b64
    if not out:
        logger.warning("[XArknightsUID·每日] 全部 wiki 图标获取失败，将回退为文字标签")
    return out


# 玩家数据 30s 进程内节流缓存：连续渲染/高频请求时不重复打森空岛 API，降低风控概率
_player_cache: dict[str, tuple[float, object]] = {}


def _cached_player(uid: str) -> object | None:
    item = _player_cache.get(uid)
    if item and time.time() - item[0] < 30:
        return item[1]
    return None


def _store_player(uid: str, data: object) -> None:
    _player_cache[uid] = (time.time(), data)


async def draw_ark_daily_img(ev: Event, bot_id: str, user_id: str):
    """渲染 ark每日 卡片图片（跟随当前 UID：当前为日服则渲染日服实时状态卡）"""
    if await ArknightsJpBind.is_current_jp(user_id, bot_id):
        return await _draw_jp_daily_img(user_id, bot_id)

    uid_list = await ArknightsBind.get_uid_list_by_game(user_id, bot_id)
    if not uid_list:
        return "请先绑定一个可用 Cred & UID 再来查询哦~"
    uid = uid_list[0]

    player_info = _cached_player(uid)
    if player_info is None:
        player_info = await ark_skd_api.get_game_player_info(uid)
        if isinstance(player_info, int):
            logger.warning(f"[XArknightsUID·每日] 获取玩家信息失败 uid={uid} code={player_info}")
            return f"❌ 获取玩家数据失败（{player_info}），请检查登录状态（Cred）是否有效"
        _store_player(uid, player_info)

    status = player_info.status

    # 理智（森空岛返回的 current 是 lastApAddTime 时刻快照，需按每 6 分钟 1 点实时推算）
    ap = status.ap
    now_ts = int(time.time())
    last_add = _safe_int(ap.lastApAddTime) or _safe_int(status.storeTs) or now_ts
    stamina_total = _safe_int(ap.max)
    stamina_cur = _safe_int(ap.current) + max(0, (now_ts - last_add) // 360)
    stamina_cur = min(stamina_cur, stamina_total) if stamina_total else stamina_cur
    stamina_percent = min(100, int(stamina_cur / stamina_total * 100)) if stamina_total else 0
    # 理智颜色：<80% 绿，81-95% 橙，>95% 红
    if stamina_percent < 80:
        stamina_color = COLOR_GREEN
    elif stamina_percent <= 95:
        stamina_color = COLOR_ORANGE
    else:
        stamina_color = URGENT_COLOR
    recovery_text, is_urgent = _fmt_recovery(
        _safe_int(ap.completeRecoveryTime),
        _safe_int(status.storeTs) or now_ts,
        stamina_cur,
        stamina_total,
    )

    # 公开招募
    recruit_list = getattr(player_info, "recruit", None) or []
    recruit_cur = sum(1 for r in recruit_list if _safe_int(getattr(r, "state", None)) == 2)
    recruit_total = len(recruit_list) if recruit_list else 4
    recruit_percent = min(100, int(recruit_cur / recruit_total * 100)) if recruit_total else 0
    fastest_ts = 0
    for r in recruit_list:
        ft = _safe_int(getattr(r, "finishTs", None))
        if ft and (_safe_int(getattr(r, "state", None)) == 2) and (fastest_ts == 0 or ft < fastest_ts):
            fastest_ts = ft

    # 剿灭作战
    campaign = getattr(player_info, "campaign", None)
    camp_cur = _safe_int(getattr(getattr(campaign, "reward", None), "current", None))
    camp_total = _safe_int(getattr(getattr(campaign, "reward", None), "total", None))
    camp_percent = min(100, int(camp_cur / camp_total * 100)) if camp_total else 0

    # 每日 / 每周任务
    routine = getattr(player_info, "routine", None)
    daily_cur = _safe_int(getattr(getattr(routine, "daily", None), "current", None))
    daily_total = _safe_int(getattr(getattr(routine, "daily", None), "total", None))
    daily_percent = min(100, int(daily_cur / daily_total * 100)) if daily_total else 0
    weekly_cur = _safe_int(getattr(getattr(routine, "weekly", None), "current", None))
    weekly_total = _safe_int(getattr(getattr(routine, "weekly", None), "total", None))
    weekly_percent = min(100, int(weekly_cur / weekly_total * 100)) if weekly_total else 0

    # 保全派驻
    tower = getattr(player_info, "tower", None)
    t_reward = getattr(tower, "reward", None)
    higher = getattr(t_reward, "higherItem", None)
    lower = getattr(t_reward, "lowerItem", None)
    tower_best = 0
    for rec in (getattr(tower, "records", None) or []):
        b = _safe_int(getattr(rec, "best", None))
        if b > tower_best:
            tower_best = b
    higher_cur = _safe_int(getattr(higher, "current", None))
    higher_total = _safe_int(getattr(higher, "total", None))
    lower_cur = _safe_int(getattr(lower, "current", None))
    lower_total = _safe_int(getattr(lower, "total", None))
    tower_term = _fmt_md(_safe_int(getattr(t_reward, "termTs", None)))

    # 基建六项
    building = getattr(player_info, "building", None)
    base = {}
    if building is not None:
        labor = getattr(building, "labor", None)
        labor_val = _safe_int(getattr(labor, "value", None))
        labor_max = _safe_int(getattr(labor, "maxValue", None))
        # 无人机同样是快照值：每 6 分钟恢复 1 架，按 lastUpdateTime 实时推算
        labor_last = _safe_int(getattr(labor, "lastUpdateTime", None)) or int(time.time())
        if labor_max:
            labor_val = min(labor_val + max(0, (now_ts - labor_last) // 360), labor_max)
        base["labor"] = f"{labor_val}/{labor_max}" if labor_max else str(labor_val)

        dorm_chars = 0
        dorm_beds = 0
        for d in (getattr(building, "dormitories", None) or []):
            dorm_chars += len(getattr(d, "chars", None) or [])
            # 方舟宿舍床位 = 宿舍等级（1~5 级对应 1~5 床位）
            dorm_beds += max(_safe_int(getattr(d, "level", None)), 3) if _safe_int(getattr(d, "level", None)) else 0
        # 休息进度：入住干员数 / 总床位
        base["rest"] = f"{dorm_chars}/{dorm_beds}" if dorm_beds else "-"

        order_val = 0
        order_max = 0
        for t in (getattr(building, "tradings", None) or []):
            order_val += len(getattr(t, "stock", None) or [])
            order_max += _safe_int(getattr(t, "stockLimit", None))
        base["order"] = f"{order_val}/{order_max}" if order_max else str(order_val)

        manu_complete = 0
        manu_capacity = 0
        for m in (getattr(building, "manufactures", None) or []):
            manu_complete += _safe_int(getattr(m, "complete", None))
            manu_capacity += _safe_int(getattr(m, "capacity", None))
        # 制造进度：当前生产总量 / 制造站总容量
        base["manufacture"] = f"{manu_complete}/{manu_capacity}" if manu_capacity else str(manu_complete)

        base["tired"] = str(len(getattr(building, "tiredChars", None) or []))

        meeting = getattr(building, "meeting", None)
        clue = getattr(meeting, "clue", None)
        if clue is not None:
            own = _safe_int(getattr(clue, "own", None))
            sharing = bool(getattr(clue, "sharing", False))
            # 线索交流：正在与其他玩家交换线索时显示状态，否则显示自有线索/5
            base["clue"] = "交流中" if sharing else f"{own}/5"
        else:
            base["clue"] = "-"
    else:
        base = {"labor": "-", "rest": "-", "order": "-", "manufacture": "-", "tired": "-", "clue": "-"}

    # 官服/B服 & 头像 & Logo & 图标
    avatar_url = ""
    logo_url = ""
    channel = ""
    cred = await ArknightsUser.get_user_attr_by_uid(uid=uid, attr="cred")
    token = await ArknightsUser.get_user_attr_by_uid(uid=uid, attr="token")
    icons: dict[str, str] = {}
    async with aiohttp.ClientSession() as session:
        try:
            if cred and token:
                channel = await ark_skd_api.get_binding_channel(cred=cred, token=token)
        except Exception as e:
            logger.warning(f"[XArknightsUID·每日] 官服/B服获取失败: {e}")
        try:
            if status.avatar and status.avatar.url:
                avatar_url = await get_webp_b64(session, status.avatar.url, 200)
        except Exception as e:
            logger.warning(f"[XArknightsUID·每日] 头像下载失败: {e}")
        logo_url = await _get_logo_b64(session)
        icons = await _get_icons_b64(session)

    context = {
        "logo_url": logo_url,
        "avatar_url": avatar_url,
        "channel": channel or "官服",
        "icons": icons,
        "user_name": getattr(status, "name", "") or str(uid),
        "uid": str(uid),
        "user_level": _safe_int(getattr(status, "level", None)),
        "stamina": {
            "cur": stamina_cur,
            "total": stamina_total,
            "percent": stamina_percent,
            "color": stamina_color,
            "recovery_text": recovery_text,
            "urgent": is_urgent,
        },
        "recruit": {
            "cur": recruit_cur,
            "total": recruit_total,
            "percent": recruit_percent,
            "color": COLOR_GREEN if recruit_percent >= 100 else COLOR_YELLOW,
            "fastest": _fmt_hhmm(fastest_ts),
        },
        "campaign": {
            "cur": camp_cur,
            "total": camp_total,
            "percent": camp_percent,
            "color": COLOR_GREEN if camp_percent >= 100 else COLOR_YELLOW,
        },
        "daily": {
            "cur": daily_cur,
            "total": daily_total,
            "percent": daily_percent,
            "color": COLOR_GREEN if daily_percent >= 100 else COLOR_YELLOW,
        },
        "weekly": {
            "cur": weekly_cur,
            "total": weekly_total,
            "percent": weekly_percent,
            "color": COLOR_GREEN if weekly_percent >= 100 else COLOR_YELLOW,
        },
        "tower": {
            "best": tower_best,
            "higher_cur": higher_cur,
            "higher_total": higher_total,
            "higher_percent": min(100, int(higher_cur / higher_total * 100)) if higher_total else 0,
            "lower_cur": lower_cur,
            "lower_total": lower_total,
            "lower_percent": min(100, int(lower_cur / lower_total * 100)) if lower_total else 0,
            "term": tower_term,
            "color": (
                COLOR_GREEN
                if (higher_total and lower_total and higher_cur >= higher_total and lower_cur >= lower_total)
                else COLOR_YELLOW
            ),
        },
        "base": base,
        "resource": {},
        "show": {
            "stamina": True,
            "recruit": True,
            "campaign": True,
            "daily": True,
            "weekly": True,
            "tower": True,
            "base": True,
            "resource": False,
        },
    }

    img_bytes = await render_html(TEMPLATE_PATH, "ark_daily_card.html", context)
    if img_bytes:
        return await convert_img(Image.open(io.BytesIO(img_bytes)))
    return "❌ HTML 渲染失败，请检查渲染环境"


async def _draw_jp_daily_img(user_id: str, bot_id: str):
    """渲染日服实时状态卡（ark每日 · 日服）

    样式与国服/官服完全一致（复用 ark_daily_card.html 模板）：
    - 理智    真实数据（status.ap / maxAp / lastApAddTime，每 6 分钟 1 点实时推算）
    - 头像    秘书干员 PRTS 头像
    - 招募/剿灭/任务/保全/基建  日服无对应接口，按空态显示（0 / -）
    - 服务器标记「日服」
    """
    jp_bind = await ArknightsJpBind.get_data_by_user(user_id, bot_id)
    if jp_bind is None or not jp_bind.yostar_uid or not jp_bind.yostar_token:
        return "请先绑定日服账号：发送「ark日服登录 <邮箱>」"

    try:
        raw = await fetch_player_raw(jp_bind.yostar_uid, jp_bind.yostar_token)
    except Exception as e:
        logger.warning(f"[XArknightsUID·每日] 日服拉取数据失败: {e}")
        return "❌ 日服数据获取失败（token 可能已失效），请重新发送「ark日服登录 <邮箱>」登录"

    user = raw.get("user") or {}
    status = user.get("status") or {}

    # 理智（实时推算）
    ap_cur, ap_max, remain_sec = calc_current_ap(status)
    stamina_percent = min(100, int(ap_cur / ap_max * 100)) if ap_max else 0
    if stamina_percent < 80:
        stamina_color = COLOR_GREEN
    elif stamina_percent <= 95:
        stamina_color = COLOR_ORANGE
    else:
        stamina_color = URGENT_COLOR
    if remain_sec and ap_max and ap_cur < ap_max:
        recovery_text = _fmt_hhmm(int(time.time()) + remain_sec)
        is_urgent = remain_sec < 4 * 3600
    else:
        recovery_text = "已回满"
        is_urgent = True

    name = status.get("nickname") or jp_bind.nickname or "-"
    uid = str(jp_bind.uid or status.get("uid") or "-")
    level = _safe_int(status.get("level"))
    secretary = status.get("secretary") or ""

    # Logo + 理智图标 + 秘书干员头像
    logo_url = ""
    icons: dict[str, str] = {}
    avatar_url = ""
    async with aiohttp.ClientSession() as session:
        logo_url = await _get_logo_b64(session)
        sanity_url = await _resolve_icon_url(session, ICON_FILES["sanity"])
        if sanity_url:
            icons["sanity"] = await get_webp_b64(session, sanity_url, 96)
        if secretary:
            try:
                avatar_url = await get_char_avatar_b64(secretary, session)
            except Exception as e:
                logger.warning(f"[XArknightsUID·每日] 日服秘书头像下载失败: {e}")

    context = {
        "logo_url": logo_url,
        "avatar_url": avatar_url,
        "channel": "日服",
        "icons": icons,
        "user_name": name,
        "uid": uid,
        "user_level": level,
        "stamina": {
            "cur": ap_cur,
            "total": ap_max,
            "percent": stamina_percent,
            "color": stamina_color,
            "recovery_text": recovery_text,
            "urgent": is_urgent,
        },
        # 日服无以下模块对应接口：按空态展示（0 / -），保持与国服完全一致的样式
        "recruit": {"cur": 0, "total": 0, "percent": 0, "color": COLOR_YELLOW, "fastest": ""},
        "campaign": {"cur": 0, "total": 0, "percent": 0, "color": COLOR_YELLOW},
        "daily": {"cur": 0, "total": 0, "percent": 0, "color": COLOR_YELLOW},
        "weekly": {"cur": 0, "total": 0, "percent": 0, "color": COLOR_YELLOW},
        "tower": {
            "best": 0,
            "higher_cur": 0,
            "higher_total": 0,
            "higher_percent": 0,
            "lower_cur": 0,
            "lower_total": 0,
            "lower_percent": 0,
            "term": "",
            "color": COLOR_YELLOW,
        },
        "base": {"labor": "-", "rest": "-", "order": "-", "manufacture": "-", "tired": "-", "clue": "-"},
        # 日服资源卡（全部有接口的真实数据；龙门币完整显示，信用点 xxx/300）
        "resource": {
            "gold": f"{_safe_int(status.get('gold')):,}" if _safe_int(status.get('gold')) else "0",
            "synthetic": _safe_int(status.get("freeDiamond")),
            "shard": _safe_int(status.get("diamondShard")),
            "hgg": _safe_int(status.get("hggShard")),
            "lgg": _safe_int(status.get("lggShard")),
            "single": _safe_int(status.get("gachaTicket")),
            "ten": _safe_int(status.get("tenGachaTicket")),
            "credit": f"{_safe_int(status.get('socialPoint'))}/300",
        },
        # 有接口的模块才渲染，没接口的不渲染（日服：理智 + 资源）
        "show": {
            "stamina": True,
            "recruit": False,
            "campaign": False,
            "daily": False,
            "weekly": False,
            "tower": False,
            "base": False,
            "resource": True,
        },
    }

    img_bytes = await render_html(TEMPLATE_PATH, "ark_daily_card.html", context)
    if img_bytes:
        return await convert_img(Image.open(io.BytesIO(img_bytes)))
    return "❌ HTML 渲染失败，请检查渲染环境"
