from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.ark_api import ark_skd_api
from ..utils.ark_api import ark_skd_api
from ..utils.database.models import (
    ArknightsBind,
    ArknightsJpBind,
    ArknightsPush,
    ArknightsUser,
)
from ..utils.error_reply import UID_HINT
from .end_login_wrapper import ArkEndLoginBot, run_end_login
from .login import SklandLogin
from ..utils.xark_db import backend, delete as own_delete, upsert as own_upsert

import asyncio
import time

# 自建后端（未装 EndUID）的登录中间态：key = f"{user_id}:{bot_id}"
_PENDING: dict[str, tuple[SklandLogin, float]] = {}
PENDING_TTL = 300


# ark登录 / ark扫码登录：复用 EndUID 登录（Cred 互通），
# 通过包装层把回复文案中的「终末地」替换为「明日方舟」
sv_ark_login = SV("ark登录", priority=5)
sv_ark_scan_login = SV("ark扫码登录", priority=5)

# ark查看 / ark退出登录
sv_ark_view = SV("ark查看", priority=5)
sv_ark_logout = SV("ark退出登录", priority=5)


@sv_ark_login.on_command(("登录", "登陆", "登入", "login", "dl"), block=True)
async def ark_login(bot: Bot, ev: Event):
    if backend() == "own":
        phone = (ev.text or "").strip()
        if not phone.isdigit() or len(phone) != 11:
            return await bot.send("请输入 11 位手机号：ark登录 138xxxxxxxx")
        try:
            sk = await asyncio.to_thread(SklandLogin, phone)
            ret = await asyncio.to_thread(sk.send_phone_code)
        except Exception as e:
            return await bot.send(f"发送验证码失败：{e}")
        if ret:
            return await bot.send(f"发送验证码失败：{ret}")
        _PENDING[f"{ev.user_id}:{ev.bot_id}"] = (sk, time.time())
        return await bot.send("验证码已发送，请回复：ark验证码 <6位验证码>")

    try:
        from gsuid_core.plugins.EndUID.EndUID.end_bind import (
            send_end_phone_login_msg,
        )
    except ImportError as _e:
        logger.error(f"[XArknightsUID] 无法导入 EndUID 登录模块: {_e}")
        return await bot.send("EndUID 插件未安装，无法使用登录功能")
    return await run_end_login(bot, ev, send_end_phone_login_msg)


@sv_ark_login.on_command(("验证码", "code"), block=True)
async def ark_login_code(bot: Bot, ev: Event):
    if backend() != "own":
        return await bot.send("已安装 EndUID，请直接使用 ark登录 / ark扫码登录")
    key = f"{ev.user_id}:{ev.bot_id}"
    item = _PENDING.get(key)
    if not item:
        return await bot.send("没有待验证的登录，请先发送：ark登录 <手机号>")
    sk, ts = item
    if time.time() - ts > PENDING_TTL:
        _PENDING.pop(key, None)
        return await bot.send("验证码已过期，请重新发送 ark登录 <手机号>")

    code = (ev.text or "").strip()
    if not code.isdigit():
        return await bot.send("验证码格式不对")
    try:
        await asyncio.to_thread(sk.token_by_phone_code, code)
        await sk.user_oauth2_v2_grant()
        await sk.generate_cred_by_code()
    except Exception as e:
        logger.warning(f"[XArknightsUID] 验证码登录失败: {e}")
        return await bot.send(f"登录失败：{e}")

    uid = str(getattr(sk, "ark_uid", "") or "")
    cred = getattr(sk, "skland_cred", "")
    token = getattr(sk, "skland_token", "")
    skd_uid = str(getattr(sk, "skland_userId", "") or "")
    if not uid or not cred:
        return await bot.send("登录返回数据不完整，请重试")
    own_upsert(ev.user_id, ev.bot_id, uid, cred, token, skd_uid)
    _PENDING.pop(key, None)
    return await bot.send(f"登录成功 ✅\nUID：{uid}\n（使用 XArknightsUID 自建账号库）")


@sv_ark_scan_login.on_command(
    ("扫码登录", "扫码登陆", "扫码登入", "扫码login", "扫码dl"),
    block=True,
)
async def ark_scan_login(bot: Bot, ev: Event):
    try:
        from gsuid_core.plugins.EndUID.EndUID.end_bind import (
            send_end_scan_login_msg,
        )
    except ImportError as _e:
        logger.error(f"[XArknightsUID] 无法导入 EndUID 扫码登录模块: {_e}")
        return await bot.send("EndUID 插件未安装，无法使用扫码登录功能")
    return await run_end_login(bot, ev, send_end_scan_login_msg)


@sv_ark_view.on_command(("查看",), block=True)
async def ark_view(bot: Bot, ev: Event):
    """查看当前绑定的全部明日方舟 UID（国服列表第 1 个为当前使用 UID；日服独立）"""
    uid_list = await ArknightsBind.get_uid_list_by_game(ev.user_id, ev.bot_id)
    jp_bind = await ArknightsJpBind.get_data_by_user(ev.user_id, ev.bot_id)
    if not uid_list and jp_bind is None:
        return await bot.send(
            "你还没有绑定明日方舟 UID。\n"
            "国服请先绑定森空岛账号：发送「ark扫码登录」或「终末地绑定 cred…」/「终末地绑定 token…」；\n"
            "日服请发送「ark日服登录 <邮箱>」"
        )

    lines = ["当前已绑定的明日方舟 UID："]
    jp_is_current = jp_bind is not None and bool(jp_bind.is_current)
    cn_is_current = not jp_is_current and bool(uid_list)
    if uid_list:
        for i, uid in enumerate(uid_list, 1):
            nick = await ArknightsUser.get_user_attr_by_uid(uid, "nickname") or ""
            # 渠道判定：官服 / B服（森空岛绑定渠道）
            channel = "官服"
            try:
                cred = await ArknightsUser.get_user_attr_by_uid(uid, "cred")
                token = await ArknightsUser.get_user_attr_by_uid(uid, "token")
                if cred and token:
                    channel = await ark_skd_api.get_binding_channel(cred, token) or "官服"
            except Exception as _e:
                logger.warning(f"[XArknightsUID] 查询 UID{uid} 渠道失败: {_e}")
            current = " ← 当前" if (i == 1 and cn_is_current) else ""
            invalid = False
            try:
                cred2 = await ArknightsUser.get_user_attr_by_uid(uid, "cred")
                token2 = await ArknightsUser.get_user_attr_by_uid(uid, "token")
                if cred2 and token2:
                    valid = await ark_skd_api.check_cred_valid(cred=cred2, token=token2)
                    invalid = valid is False
            except Exception:
                invalid = False
            expired = "（登录已失效）" if invalid else ""
            lines.append(f"{i}. [{channel}] {nick} ({uid}){current}{expired}")
        lines.append("发送「ark切换uid 481617362」可切换当前使用的 UID")

    if jp_bind is not None:
        idx = len(uid_list or []) + 1
        nick = jp_bind.nickname or ""
        jp_uid = jp_bind.uid or "-"
        current = " ← 当前" if jp_is_current else ""
        lines.append(f"{idx}. [日服] {nick} ({jp_uid}){current}")

    lines.append("当前 UID 决定所有数据命令（ark卡片/ark每日 等）的数据来源")
    return await bot.send("\n".join(lines))


@sv_ark_logout.on_command(("退出登录", "退出登陆", "注销"), block=True)
async def ark_logout(bot: Bot, ev: Event):
    user_id = ev.user_id
    bot_id = ev.bot_id

    if backend() == "own":
        n = own_delete(user_id, bot_id)
        return await bot.send("已退出登录" if n else "当前没有登录记录")

    # 1. 获取 EndBind 绑定记录，收集已绑定 UID
    try:
        from gsuid_core.plugins.EndUID.EndUID.utils.database.models import (
            EndBind,
            EndUser,
        )
    except ImportError as _e:
        logger.error(f"[XArknightsUID] 无法导入 EndUID 数据库模型: {_e}")
        return await bot.send("EndUID 插件未安装，无法使用退出登录功能")

    bind = await EndBind.get_data_by_user_id(user_id, bot_id)
    uid_list = []
    if bind:
        uid_list = [u for u in (bind.uid or "").split("_") if u]
        ark_uid_list = [u for u in (bind.ark_uid or "").split("_") if u]
        uid_list += ark_uid_list
    uid_list = list(dict.fromkeys(uid_list))

    # 2. 删除 EndUser 记录（终末地 + 明日方舟，该用户该 bot 下所有行）
    deleted_users = 0
    for uid in uid_list:
        try:
            ok = await EndUser.delete_end_user(
                uid, user_id, bot_id, game_id=None
            )
            if ok:
                deleted_users += 1
        except Exception as _e:
            logger.warning(f"[XArknightsUID] 删除 EndUser[{uid}] 失败: {_e}")

    # 3. 删除 EndBind 绑定记录（含终末地 uid 与 ark_uid）
    bind_deleted = False
    if bind:
        try:
            bind_deleted = await EndBind.delete_bind(user_id, bot_id)
        except Exception as _e:
            logger.warning(f"[XArknightsUID] 删除 EndBind 失败: {_e}")

    # 4. 删除 XArknightsPush 推送配置
    push_deleted = 0
    for uid in uid_list:
        try:
            if await ArknightsPush.delete_push_data_by_uid(uid):
                push_deleted += 1
        except Exception as _e:
            logger.warning(f"[XArknightsUID] 删除推送配置[{uid}] 失败: {_e}")

    if not uid_list and not bind:
        return await bot.send("你尚未登录，无需退出登录")

    msg = "已退出登录，终末地UID 、明日方舟UID、登录记录已被删除"
    return await bot.send(msg)
