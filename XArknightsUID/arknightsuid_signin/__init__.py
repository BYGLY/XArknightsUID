from gsuid_core.aps import scheduler
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.subscribe import gs_subscribe
from gsuid_core.sv import SV
from gsuid_core.utils.database.api import get_uid

from ..arknightsuid_config.ark_config import ArkConfig
from ..utils.batch_report import push_to_subscribers as push_subscribers
from ..utils.batch_report import send_report, summarize
from ..utils.database.models import ArknightsBind, ArknightsJpBind, ArknightsUser
from .sign import auto_sign_all, sign_in
from .sign_state import signing_state

SIGN_TIME = ArkConfig.get_config("SignTime").data
TASK_NAME_SIGN_RESULT = "订阅签到结果"

sv_sign = SV("森空岛签到")
sv_sign_switch = SV("自动签到")
sv_sign_all = SV("全部签到", pm=0)
sv_sign_sub = SV("订阅签到结果")


# ===================== 定时自动签到 =====================
# 每日 SignTime 时间执行；开启条件 SchedSignin；状态文件防止与手动"全部签到"重复执行
@scheduler.scheduled_job("cron", hour=SIGN_TIME[0], minute=SIGN_TIME[1])
async def ark_sign_at_night():
    if not ArkConfig.get_config("SchedSignin").data:
        return
    if signing_state.is_signing():
        logger.info("[ARK签到] 已有签到任务在执行，跳过本次定时触发")
        return
    signing_state.set_state("auto")
    try:
        result = await auto_sign_all()
        await send_sign_report(result)
        await push_to_subscribers(result)
    finally:
        signing_state.clear_state()


# ===================== 手动签到 =====================
@sv_sign.on_fullmatch("签到")
async def get_sign_func(bot: Bot, ev: Event):
    await bot.logger.info(f"[ARK签到]QQ号: {ev.user_id}")
    if await ArknightsJpBind.is_current_jp(ev.user_id, ev.bot_id):
        await bot.send(
            "当前 UID 为日服账号，签到仅支持国服；"
            "发送「ark切换uid <UID>」切换回国服后再使用"
        )
        return None
    ark_uid = await get_uid(bot, ev, bind_model=ArknightsBind)
    if ark_uid is None:
        await bot.send("你还没有绑定UID噢,请使用[ark绑定uid123]完成绑定!")
        return None
    await bot.logger.info(f"[ARK签到]UID: {ark_uid}")
    await bot.send(await sign_in(ark_uid))
    return None


# ===================== 自动签到开关（用户级） =====================
@sv_sign_switch.on_fullmatch(("开启自动签到", "自动签到"))
async def enable_auto_sign(bot: Bot, ev: Event):
    ark_uid = await get_uid(bot, ev, bind_model=ArknightsBind)
    if ark_uid is None:
        await bot.send("你还没有绑定UID噢,请使用[ark绑定uid123]完成绑定!")
        return None
    await ArknightsUser.update_user_attr_by_uid(ark_uid, "sign_switch", "on")
    await bot.send("✅ 已开启自动签到（每日定时自动森空岛签到，结果私聊推送）")


@sv_sign_switch.on_fullmatch(("关闭自动签到", "停止自动签到"))
async def disable_auto_sign(bot: Bot, ev: Event):
    ark_uid = await get_uid(bot, ev, bind_model=ArknightsBind)
    if ark_uid is None:
        await bot.send("你还没有绑定UID噢,请使用[ark绑定uid123]完成绑定!")
        return None
    await ArknightsUser.update_user_attr_by_uid(ark_uid, "sign_switch", "off")
    await bot.send("✅ 已关闭自动签到")


# ===================== 全部签到（管理员） =====================
@sv_sign_all.on_fullmatch("全部签到")
async def sign_all(bot: Bot, ev: Event):
    if signing_state.is_signing():
        state = signing_state.get_state()
        st = "自动签到" if state and state.get("type") == "auto" else "全部签到"
        await bot.send(f"[方舟签到] 正在执行{st}，请稍后...")
        return None
    signing_state.set_state("manual")
    await bot.send("[方舟签到] 全部签到开始执行...")
    try:
        result = await auto_sign_all()
        await send_sign_report(result)
        await push_to_subscribers(result)
        await bot.send(build_summary(result))
    finally:
        signing_state.clear_state()


# ===================== 订阅/取消订阅签到结果 =====================
@sv_sign_sub.on_fullmatch(("订阅签到结果", "取消订阅签到结果"))
async def sign_result_sub(bot: Bot, ev: Event):
    if "取消" in ev.raw_text:
        option = "关闭"
        await gs_subscribe.delete_subscribe("single", TASK_NAME_SIGN_RESULT, ev)
    else:
        option = "开启"
        await gs_subscribe.add_subscribe("single", TASK_NAME_SIGN_RESULT, ev)
    await bot.send(f"[方舟签到] 已{option}订阅签到结果")


# ===================== 签到结果统计与推送 =====================
def build_summary(result: dict) -> str:
    return summarize(result, "[方舟签到]", "签到")


async def push_to_subscribers(result: dict):
    """把签到结果推送给订阅者（gs_subscribe）"""
    subscribes = await gs_subscribe.get_subscribe(TASK_NAME_SIGN_RESULT)
    await push_subscribers(subscribes, build_summary(result), "签到")


async def send_sign_report(result: dict):
    """发送签到结果推送（私聊 + 群聊，文案例由共享实现统一维护）"""
    await send_report(result, "签到", "以下为签到失败报告:")
