"""日服（Yostar JP）玩家数据卡片渲染（HTML -> JPEG）"""
import io
from datetime import datetime
from pathlib import Path
from typing import Union

from gsuid_core.logger import logger
from gsuid_core.utils.image.convert import convert_img
from PIL import Image

from ..arknightsuid_card.render_utils import render_html
from ..utils.api.jp.jp_api import calc_current_ap

TEMPLATE_PATH = Path(__file__).parent / "templates"


def _fmt_num(n) -> str:
    """千分位格式化数字"""
    try:
        return f"{int(n):,}"
    except Exception:
        return str(n)


def _fmt_ts(ts) -> str:
    if not ts:
        return "-"
    try:
        if int(ts) > 10_000_000_000:
            ts = int(ts) // 1000
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")
    except Exception:
        return "-"


def _fmt_remain(sec: int) -> str:
    """回满理智剩余时间 -> HH:MM:SS / MM:SS"""
    if sec <= 0:
        return "已回满"
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}小时{m}分"
    return f"{m}分{s}秒"


def parse_player_context(raw: dict) -> dict:
    """从日服 raw 数据（account/syncData）提取卡片展示字段"""
    user = raw.get("user", {}) or {}
    status = user.get("status", {}) or {}
    troop = user.get("troop", {}) or {}

    ap, max_ap, remain_sec = calc_current_ap(status)
    pay_diamond = int(status.get("payDiamond", 0) or 0)
    free_diamond = int(status.get("freeDiamond", 0) or 0)

    return {
        "nickname": status.get("nickName") or "未知博士",
        "nickNumber": status.get("nickNumber") or "",
        "level": int(status.get("level", 0) or 0),
        "exp": int(status.get("exp", 0) or 0),
        "uid": status.get("uid") or "-",
        "serverName": "日服 (Yostar JP)",
        "resume": status.get("resume") or "",
        "registerDate": _fmt_ts(status.get("registerTs")),
        "lastOnline": _fmt_ts(status.get("lastOnlineTs")),
        # 理智
        "apCurrent": ap,
        "apMax": max_ap,
        "apPct": round(ap / max_ap * 100) if max_ap else 0,
        "apRemain": _fmt_remain(remain_sec),
        # 资源
        "diamond": pay_diamond + free_diamond,               # 源石
        "orundum": int(status.get("diamondShard", 0) or 0),  # 合成玉
        "lmb": int(status.get("gold", 0) or 0),              # 龙门币
        "gacha": int(status.get("gachaTicket", 0) or 0),     # 单抽凭证
        "gacha10": int(status.get("tenGachaTicket", 0) or 0),  # 十连凭证
        "hgg": int(status.get("hggShard", 0) or 0),          # 黄票
        "lgg": int(status.get("lggShard", 0) or 0),          # 绿票
        "social": int(status.get("socialPoint", 0) or 0),    # 信用
        "charCount": len((troop or {}).get("chars", {}) or {}),
    }


async def draw_jp_card(raw: dict) -> Union[bytes, str]:
    """渲染日服玩家数据卡片"""
    context = parse_player_context(raw)
    context["fmt"] = _fmt_num
    logger.info(
        f"[XArknightsUID·日服] 渲染卡片: {context['nickname']} "
        f"Lv.{context['level']} UID={context['uid']}"
    )
    img_bytes = await render_html(TEMPLATE_PATH, "jp_card.html", context)
    if not img_bytes:
        return "❌ 日服卡片渲染失败"
    try:
        return await convert_img(Image.open(io.BytesIO(img_bytes)))
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 图片转换失败: {e}")
        return "❌ 日服卡片图片转换失败"
