"""明日方舟日服（Yostar JP）命令：登录 / 绑定 / 查看 / 退出

命令前缀均为 ark（不带「方舟」二字）：
    ark日服登录 <邮箱>               邮箱验证码登录（自动存 token）
    ark日服绑定 <yostar_uid> <yostar_token>   直接绑定已有 token
    ark日服 / ark日服查看            查看日服玩家数据卡片
    ark日服退出                     解除日服绑定
"""
import re

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.database.models import ArknightsJpBind
from .draw_jp_card import draw_jp_card

sv_jp_login = SV("ark日服登录", priority=5)
sv_jp_bind = SV("ark日服绑定", priority=5)
sv_jp_view = SV("ark日服", priority=5)
sv_jp_logout = SV("ark日服退出", priority=5)

_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")


def _err_msg(e: Exception) -> str:
    msg = str(e) or e.__class__.__name__
    return f"日服请求失败：{msg}"


async def _login_and_fetch(yostar_uid: str, yostar_token: str):
    """登录日服并拉取玩家数据；返回 (raw, 错误信息)"""
    from ..utils.api.jp import fetch_player_raw

    try:
        raw = await fetch_player_raw(yostar_uid, yostar_token)
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 拉取数据失败: {e}")
        return None, _err_msg(e)
    return raw, None


@sv_jp_login.on_prefix("日服登录", block=True)
async def jp_login(bot: Bot, ev: Event):
    from ..utils.api.jp import arkprts_available, get_token_from_code, send_email_code

    if not arkprts_available():
        return await bot.send("未安装 arkprts 库，请先执行：uv pip install arkprts")

    email = ev.text.strip().lower()
    if not email or not _EMAIL_RE.match(email):
        return await bot.send(
            "请输入正确的邮箱格式，例如：ark日服登录 example@mail.com"
        )

    # 1. 发送验证码
    try:
        await send_email_code(email)
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 发送验证码失败: {e}")
        return await bot.send(f"验证码发送失败：{_err_msg(e)}")

    # 2. 等待用户回复验证码
    code = await bot.receive_resp(
        f"验证码已发送至 {email}，请回复收到的验证码（取消请回复任意非数字内容）"
    )
    if code is None or not code.text.strip().isdigit():
        return await bot.send("已取消日服登录")

    # 3. 验证码换 token
    try:
        yostar_uid, yostar_token = await get_token_from_code(email, code.text.strip())
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 验证码校验失败: {e}")
        return await bot.send(f"验证码校验失败：{_err_msg(e)}")

    # 4. 拉数据验证并展示
    await bot.send("验证成功，正在拉取日服玩家数据…")
    raw, err = await _login_and_fetch(yostar_uid, yostar_token)
    if raw is None:
        return await bot.send(f"{err}\n如需重试请重新发送「ark日服登录 <邮箱>」")

    user = raw.get("user", {}) or {}
    status = user.get("status", {}) or {}
    nickname = status.get("nickName") or "未知博士"
    uid = status.get("uid") or ""
    level = int(status.get("level", 0) or 0)

    # 5. 存库（覆盖同用户旧绑定）
    old = await ArknightsJpBind.get_data_by_user(ev.user_id, ev.bot_id)
    if old:
        await ArknightsJpBind.update_data(
            ev.user_id,
            ev.bot_id,
            uid=uid,
            yostar_uid=yostar_uid,
            yostar_token=yostar_token,
            nickname=nickname,
            level=level,
        )
    else:
        await ArknightsJpBind.insert_data(
            ev.user_id,
            ev.bot_id,
            uid=uid,
            yostar_uid=yostar_uid,
            yostar_token=yostar_token,
            nickname=nickname,
            level=level,
        )
    logger.info(
        f"[XArknightsUID·日服] 绑定成功: QQ={ev.user_id} "
        f"yostar_uid={yostar_uid} game_uid={uid} {nickname}"
    )
    im = await draw_jp_card(raw)
    return await bot.send(im)


@sv_jp_bind.on_prefix("日服绑定", block=True)
async def jp_bind(bot: Bot, ev: Event):
    from ..utils.api.jp import arkprts_available

    if not arkprts_available():
        return await bot.send("未安装 arkprts 库，请先执行：uv pip install arkprts")

    args = ev.text.strip().split()
    if len(args) < 2:
        return await bot.send(
            "格式：ark日服绑定 <yostar_uid> <yostar_token>\n"
            "（yostar_uid 与 yostar_token 可在日服网页端登录后获取，或由「ark日服登录」自动保存）"
        )
    yostar_uid, yostar_token = args[0].strip(), args[1].strip()
    if not yostar_uid or not yostar_token:
        return await bot.send("yostar_uid 或 yostar_token 不能为空")

    await bot.send("正在验证凭证并拉取日服玩家数据…")
    raw, err = await _login_and_fetch(yostar_uid, yostar_token)
    if raw is None:
        return await bot.send(f"{err}\n凭证可能已失效，请重新获取后再绑定")

    user = raw.get("user", {}) or {}
    status = user.get("status", {}) or {}
    nickname = status.get("nickName") or "未知博士"
    uid = status.get("uid") or ""
    level = int(status.get("level", 0) or 0)

    old = await ArknightsJpBind.get_data_by_user(ev.user_id, ev.bot_id)
    if old:
        await ArknightsJpBind.update_data(
            ev.user_id,
            ev.bot_id,
            uid=uid,
            yostar_uid=yostar_uid,
            yostar_token=yostar_token,
            nickname=nickname,
            level=level,
        )
    else:
        await ArknightsJpBind.insert_data(
            ev.user_id,
            ev.bot_id,
            uid=uid,
            yostar_uid=yostar_uid,
            yostar_token=yostar_token,
            nickname=nickname,
            level=level,
        )
    logger.info(
        f"[XArknightsUID·日服] 绑定成功: QQ={ev.user_id} "
        f"yostar_uid={yostar_uid} game_uid={uid} {nickname}"
    )
    im = await draw_jp_card(raw)
    return await bot.send(im)


@sv_jp_view.on_command(("日服", "日服查看"), block=True)
async def jp_view(bot: Bot, ev: Event):
    from ..utils.api.jp import arkprts_available

    if not arkprts_available():
        return await bot.send("未安装 arkprts 库，请先执行：uv pip install arkprts")

    bind = await ArknightsJpBind.get_data_by_user(ev.user_id, ev.bot_id)
    if bind is None or not bind.yostar_uid or not bind.yostar_token:
        return await bot.send(
            "你还没有绑定日服账号。\n"
            "请发送「ark日服登录 <邮箱>」进行邮箱验证码登录，"
            "或发送「ark日服绑定 <yostar_uid> <yostar_token>」直接绑定。"
        )

    await bot.send("正在拉取日服玩家数据…")
    raw, err = await _login_and_fetch(bind.yostar_uid, bind.yostar_token)
    if raw is None:
        return await bot.send(
            f"{err}\ntoken 可能已失效，请重新发送「ark日服登录 <邮箱>」登录"
        )

    user = raw.get("user", {}) or {}
    status = user.get("status", {}) or {}
    nickname = status.get("nickName") or bind.nickname or "未知博士"
    level = int(status.get("level", bind.level or 0) or 0)
    uid = status.get("uid") or bind.uid or ""
    if bind.nickname != nickname or bind.level != level or bind.uid != uid:
        await ArknightsJpBind.update_data(
            ev.user_id, ev.bot_id, uid=uid, nickname=nickname, level=level
        )

    im = await draw_jp_card(raw)
    return await bot.send(im)


@sv_jp_logout.on_command(("日服退出",), block=True)
async def jp_logout(bot: Bot, ev: Event):
    ok = await ArknightsJpBind.delete_by_user(ev.user_id, ev.bot_id)
    if ok:
        return await bot.send("已解除日服绑定")
    return await bot.send("你还没有绑定日服账号")
