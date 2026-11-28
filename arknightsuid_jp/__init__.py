"""明日方舟日服（Yostar JP）命令：登录 / 绑定 / 退出

命令前缀均为 ark（不带「方舟」二字）：
    ark日服登录 <邮箱>               游戏验证码登录（自动保存游戏 token，恢复卡片/每日）
    ark日服抽卡登录 <邮箱>           网页滑块登录（保存抽卡记录会话 YSSID，ark抽卡 用）
    ark日服绑定 <yostar_uid> <yostar_token>   直接绑定已有 token
    ark日服退出                     解除日服绑定

数据卡片渲染统一走「ark卡片」（国服同款样式，服务器标记为日服）。
"""
import re

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.database.models import ArknightsJpBind

sv_jp_login = SV("ark日服登录", priority=5)
sv_jp_gacha_login = SV("ark日服抽卡登录", priority=5)
sv_jp_bind = SV("ark日服绑定", priority=5)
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


async def _save_bind(
    user_id: str,
    bot_id: str,
    yostar_uid: str,
    yostar_token: str,
    raw: dict,
    yssid: str | None = None,
    yssid_sig: str | None = None,
    portal_email: str | None = None,
) -> str:
    """保存/更新日服游戏绑定，返回展示消息（不覆盖已存在的抽卡会话）"""
    user = raw.get("user", {}) or {}
    status = user.get("status", {}) or {}
    nickname = status.get("nickName") or "未知博士"
    uid = status.get("uid") or ""
    level = int(status.get("level", 0) or 0)

    old = await ArknightsJpBind.get_data_by_user(user_id, bot_id)
    if old:
        fields = dict(
            uid=uid,
            yostar_uid=yostar_uid,
            yostar_token=yostar_token,
            nickname=nickname,
            level=level,
        )
        if yssid:
            fields.update(
                yssid=yssid,
                yssid_sig=yssid_sig,
                portal_email=portal_email,
            )
        await ArknightsJpBind.update_data(user_id, bot_id, **fields)
    else:
        await ArknightsJpBind.insert_data(
            user_id,
            bot_id,
            uid=uid,
            yostar_uid=yostar_uid,
            yostar_token=yostar_token,
            yssid=yssid,
            yssid_sig=yssid_sig,
            portal_email=portal_email,
            nickname=nickname,
            level=level,
        )
    logger.info(
        f"[XArknightsUID·日服] 绑定成功: QQ={user_id} "
        f"yostar_uid={yostar_uid} game_uid={uid} {nickname} portal={'有' if yssid else '无'}"
    )
    msg = f"日服绑定成功：{nickname} (UID {uid})，发送「ark卡片」查看数据卡片"
    if yssid:
        msg += "\n抽卡记录会话已保存，发送「ark抽卡」可查看抽卡记录"
    return msg


@sv_jp_login.on_prefix("日服登录", block=True)
async def jp_login(bot: Bot, ev: Event):
    """游戏验证码登录：换取 yostar_uid + yostar_token（卡片/每日用）"""
    from ..utils.api.jp import arkprts_available, get_token_from_code, send_email_code

    if not arkprts_available():
        return await bot.send("未安装 arkprts 库，请先执行：uv pip install arkprts")

    email = ev.text.strip().lower()
    if not email or not _EMAIL_RE.match(email):
        return await bot.send(
            "请输入正确的邮箱格式，例如：ark日服登录 example@mail.com"
        )

    # 1. 发送游戏验证码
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

    # 3. 验证码换游戏 token
    try:
        yostar_uid, yostar_token = await get_token_from_code(email, code.text.strip())
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 验证码校验失败: {e}")
        return await bot.send(f"验证码校验失败：{_err_msg(e)}")

    # 4. 拉数据验证并保存
    await bot.send("验证成功，正在拉取日服玩家数据…")
    raw, err = await _login_and_fetch(yostar_uid, yostar_token)
    if raw is None:
        return await bot.send(f"{err}\n如需重试请重新发送「ark日服登录 <邮箱>」")

    msg = await _save_bind(ev.user_id, ev.bot_id, yostar_uid, yostar_token, raw)
    return await bot.send(msg)


@sv_jp_gacha_login.on_prefix("日服抽卡登录", block=True)
async def jp_gacha_login(bot: Bot, ev: Event):
    """网页滑块登录：换取抽卡记录会话（YSSID/token，ark抽卡 用）"""
    from ..utils.api.jp import portal_login

    email = ev.text.strip().lower()
    if not email or not _EMAIL_RE.match(email):
        return await bot.send(
            "请输入正确的邮箱格式，例如：ark日服抽卡登录 example@mail.com"
        )

    await bot.send(
        "请完成日服账号中心网页登录（获取抽卡记录会话）：\n\n"
        "👉 打开：https://account.yostar.co.jp/login\n\n"
        f"1. 输入邮箱 {email}\n"
        "2. 完成滑块验证（验证码将发送到该邮箱）\n"
        "3. 把收到的验证码回复给我"
    )

    code = await bot.receive_resp("请回复网页验证码（取消请回复任意非数字内容）")
    if code is None or not code.text.strip().isdigit():
        return await bot.send("已取消日服抽卡登录")

    try:
        yssid, yssid_sig = await portal_login(email, code.text.strip())
    except Exception as e:
        logger.error(f"[XArknightsUID·日服] 网页登录失败: {e}")
        return await bot.send(
            f"网页登录失败：{_err_msg(e)}\n如需重试请重新发送「ark日服抽卡登录 <邮箱>」"
        )

    old = await ArknightsJpBind.get_data_by_user(ev.user_id, ev.bot_id)
    if old:
        await ArknightsJpBind.update_data(
            ev.user_id,
            ev.bot_id,
            yssid=yssid,
            yssid_sig=yssid_sig,
            portal_email=email,
        )
    else:
        await ArknightsJpBind.insert_data(
            ev.user_id,
            ev.bot_id,
            yssid=yssid,
            yssid_sig=yssid_sig,
            portal_email=email,
            is_current=True,
        )
    logger.info(f"[XArknightsUID·日服] 抽卡记录会话已保存: QQ={ev.user_id}")
    return await bot.send("抽卡记录会话已保存，发送「ark抽卡」可查看抽卡记录")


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

    msg = await _save_bind(ev.user_id, ev.bot_id, yostar_uid, yostar_token, raw)
    return await bot.send(msg)


@sv_jp_logout.on_command(("日服退出",), block=True)
async def jp_logout(bot: Bot, ev: Event):
    ok = await ArknightsJpBind.delete_by_user(ev.user_id, ev.bot_id)
    if ok:
        return await bot.send("已解除日服绑定")
    return await bot.send("你还没有绑定日服账号")
