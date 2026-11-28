"""明日方舟日服抽卡记录：ark抽卡 <YSSID> <YSSID.sig>

直接接收用户输入的 Yostar 网页会话 Cookie，拉取全量抽卡记录并渲染成图片。
也支持不填参数（沿用 ark日服登录 时保存的会话）。
"""
import re
from types import SimpleNamespace

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.database.models import ArknightsJpBind
from .draw_ark_gacha import draw_gacha_card

sv_ark_gacha = SV("ark日服抽卡", priority=5)
sv_ark_gacha_help = SV("ark日服抽卡帮助", priority=10)
sv_ark_gacha_refresh = SV("ark日服抽卡刷新", priority=9)

USAGE = (
    "用法：ark日服抽卡 <YSSID> <YSSID.sig>\n"
    "例：ark日服抽卡 1a2b3c... 4d5e6f...\n"
    "两个值从浏览器 F12 → Application → Cookies → account.yostar.co.jp 里复制；\n"
    "也可以直接粘贴整行：YSSID=xxx; YSSID.sig=yyy"
)

_PAIR = re.compile(r"YSSID\s*=\s*([^;\s]+)\s*;?\s*YSSID\.sig\s*=\s*([^;\s]+)", re.I)


def parse_cookie(text: str) -> tuple[str, str]:
    """从用户输入里解析出 (yssid, yssid_sig)"""
    text = (text or "").strip()
    if not text:
        return "", ""
    m = _PAIR.search(text)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    parts = [p for p in re.split(r"[\s;,]+", text) if p]
    if len(parts) >= 2:
        return parts[0], parts[1]
    if len(parts) == 1:
        return parts[0], ""
    return "", ""


@sv_ark_gacha.on_command(("日服抽卡", "日服抽卡记录"))
async def send_gacha_record(bot: Bot, ev: Event):
    user_id = ev.at if ev.at else ev.user_id

    # "ark日服抽卡帮助" 会先被 on_command("日服抽卡") 匹配到，这里拦下来
    text = (ev.text or "").strip()
    if text.startswith("帮助"):
        return await send_gacha_help(bot, ev)

    await bot.logger.info("[XArknightsUID·日服] 开始执行[ark抽卡]")

    yssid, sig = parse_cookie(ev.text)
    nickname = "博士"
    uid = ""

    if not yssid:
        bind = await ArknightsJpBind.get_data_by_user(user_id, ev.bot_id)
        if bind is None or not bind.yssid:
            return await bot.send(USAGE)
        yssid, sig = bind.yssid, bind.yssid_sig or ""
        nickname, uid = bind.nickname or nickname, bind.uid or ""

    if yssid:
        # 记住会话，方便之后「ark日服抽卡刷新」直接复用
        try:
            row = await ArknightsJpBind.get_data_by_user(user_id, ev.bot_id)
            if row is None:
                await ArknightsJpBind.insert_data(
                    user_id, ev.bot_id, yssid=yssid, yssid_sig=sig
                )
            else:
                await ArknightsJpBind.update_data(
                    user_id, ev.bot_id, yssid=yssid, yssid_sig=sig
                )
        except Exception as e:
            logger.warning(f"[XArknightsUID·日服] 保存会话失败: {e}")

    await bot.send("正在拉取日服抽卡记录…")
    from ..utils.api.jp import fetch_gacha_records

    try:
        records = await fetch_gacha_records(yssid, sig)
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 抽卡记录拉取失败: {e}")
        return await bot.send(
            f"抽卡记录拉取失败：{e}\n"
            "Cookie 可能已过期，请在浏览器重新登录 account.yostar.co.jp 后复制新的 YSSID"
        )

    if not records:
        return await bot.send("暂无抽卡记录（Cookie 有效但账号无记录）")

    ctx = SimpleNamespace(nickname=nickname, uid=uid)
    try:
        img = await draw_gacha_card(ctx, records)
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 抽卡卡片渲染失败: {e}")
        return await bot.send(f"抽卡卡片渲染失败：{e}")
    return await bot.send(img)


# 帮助统一由 send_gacha_record 里的守卫分发，避免与 on_command 重复响应
async def send_gacha_help(bot: Bot, ev: Event):
    await bot.send(
        "【明日方舟 · 日服抽卡记录】\n\n"
        "指令：ark日服抽卡 <YSSID> <YSSID.sig>\n"
        "也可整行粘贴：ark日服抽卡 YSSID=xxx; YSSID.sig=yyy\n\n"
        "Cookie 获取：浏览器登录 account.yostar.co.jp → F12\n"
        "→ Application → Cookies → account.yostar.co.jp\n"
        "→ 复制 YSSID 与 YSSID.sig 两个值\n\n"
        "不填参数时会使用「ark日服登录」保存的会话。\n"
        "Cookie 过期后重新复制即可。"
    )


@sv_ark_gacha_refresh.on_fullmatch(("日服抽卡刷新", "刷新日服抽卡"))
async def refresh_gacha(bot: Bot, ev: Event):
    bind = await ArknightsJpBind.get_data_by_user(ev.user_id, ev.bot_id)
    if bind is None or not bind.yssid:
        return await bot.send(
            "还没有保存的日服会话。\n先发一次：ark日服抽卡 <YSSID> <YSSID.sig>，之后就能用本指令直接刷新。"
        )
    await bot.send("正在刷新日服抽卡记录…")
    from ..utils.api.jp import fetch_gacha_records

    try:
        records = await fetch_gacha_records(bind.yssid, bind.yssid_sig or "")
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 刷新失败: {e}")
        return await bot.send(f"刷新失败：{e}\nCookie 可能已过期，请重新发送 ark日服抽卡 <YSSID> <sig>")

    if not records:
        return await bot.send("暂无抽卡记录")

    ctx = SimpleNamespace(nickname=bind.nickname or "博士", uid=bind.uid or "")
    try:
        img = await draw_gacha_card(ctx, records)
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 渲染失败: {e}")
        return await bot.send(f"抽卡卡片渲染失败：{e}")
    return await bot.send(img)
