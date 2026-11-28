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
from .check import auto_check_all, check_in
from .check_state import checking_state

CHECK_TIME = ArkConfig.get_config("CheckTime").data
TASK_NAME_CHECK_RESULT = "订阅检票结果"

sv_check = SV("森空岛检票")
sv_check_switch = SV("自动检票")
sv_check_all = SV("全部检票", pm=0)
sv_check_sub = SV("订阅检票结果")


# ===================== 定时自动检票 =====================
# 每日 CheckTime 时间执行；开启条件 SchedCheckin；状态文件防止与手动"全部检票"重复执行
@scheduler.scheduled_job("cron", hour=CHECK_TIME[0], minute=CHECK_TIME[1])
async def ark_check_at_night():
    if not ArkConfig.get_config("SchedCheckin").data:
        return
    if checking_state.is_checking():
        logger.info("[ARK检票] 已有检票任务在执行，跳过本次定时触发")
        return
    checking_state.set_state("auto")
    try:
        result = await auto_check_all()
        await send_check_report(result)
        await push_to_subscribers(result)
    finally:
        checking_state.clear_state()


# ===================== 手动检票 =====================
@sv_check.on_fullmatch("检票")
async def get_check_func(bot: Bot, ev: Event):
    await bot.logger.info(f"[ARK检票]QQ号: {ev.user_id}")
    if await ArknightsJpBind.is_current_jp(ev.user_id, ev.bot_id):
        await bot.send(
            "当前 UID 为日服账号，检票仅支持国服；"
            "发送「ark切换uid <UID>」切换回国服后再使用"
        )
        return None
    ark_uid = await get_uid(bot, ev, bind_model=ArknightsBind)
    if ark_uid is None:
        await bot.send("你还没有绑定UID噢,请使用[ark绑定uid123]完成绑定!")
        return None
    await bot.logger.info(f"[ARK检票]UID: {ark_uid}")
    await bot.send(await check_in(ark_uid))
    return None


# ===================== 自动检票开关（用户级） =====================
@sv_check_switch.on_fullmatch(("开启自动检票", "自动检票"))
async def enable_auto_check(bot: Bot, ev: Event):
    ark_uid = await get_uid(bot, ev, bind_model=ArknightsBind)
    if ark_uid is None:
        await bot.send("你还没有绑定UID噢,请使用[ark绑定uid123]完成绑定!")
        return None
    checking_state.set_switch(ark_uid, "on")
    await bot.send("✅ 已开启自动检票（每日定时自动森空岛检票，结果私聊推送）")


@sv_check_switch.on_fullmatch(("关闭自动检票", "停止自动检票"))
async def disable_auto_check(bot: Bot, ev: Event):
    ark_uid = await get_uid(bot, ev, bind_model=ArknightsBind)
    if ark_uid is None:
        await bot.send("你还没有绑定UID噢,请使用[ark绑定uid123]完成绑定!")
        return None
    checking_state.set_switch(ark_uid, "off")
    await bot.send("✅ 已关闭自动检票")


# ===================== 全部检票（管理员） =====================
@sv_check_all.on_fullmatch("全部检票")
async def check_all(bot: Bot, ev: Event):
    if checking_state.is_checking():
        state = checking_state.get_state()
        st = "自动检票" if state and state.get("type") == "auto" else "全部检票"
        await bot.send(f"[ARK检票] 正在执行{st}，请稍后...")
        return None
    checking_state.set_state("manual")
    await bot.send("[ARK检票] 全部检票开始执行...")
    try:
        result = await auto_check_all()
        await send_check_report(result)
        await push_to_subscribers(result)
        await bot.send(build_summary(result))
    finally:
        checking_state.clear_state()


# ===================== 订阅/取消订阅检票结果 =====================
@sv_check_sub.on_fullmatch(("订阅检票结果", "取消订阅检票结果"))
async def check_result_sub(bot: Bot, ev: Event):
    if "取消" in ev.raw_text:
        option = "关闭"
        await gs_subscribe.delete_subscribe("single", TASK_NAME_CHECK_RESULT, ev)
    else:
        option = "开启"
        await gs_subscribe.add_subscribe("single", TASK_NAME_CHECK_RESULT, ev)
    await bot.send(f"[ARK检票] 已{option}订阅检票结果")


# ===================== 检票结果统计与推送 =====================
def build_summary(result: dict) -> str:
    return summarize(result, "[ARK检票]", "检票")


async def push_to_subscribers(result: dict):
    """把检票结果推送给订阅者（gs_subscribe）"""
    subscribes = await gs_subscribe.get_subscribe(TASK_NAME_CHECK_RESULT)
    await push_subscribers(subscribes, build_summary(result), "检票")


async def send_check_report(result: dict):
    """发送检票结果推送（私聊 + 群聊）"""
    await send_report(result, "检票", "以下为检票失败报告:")
