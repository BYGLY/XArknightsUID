from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from .draw_ark_daily import draw_ark_daily_img

sv_ark_daily = SV("ark每日")


@sv_ark_daily.on_fullmatch(
    (
        "每日",
        "每周",
        "日常",
        "mr",
        "实时便笺",
        "便笺",
        "便签",
    )
)
async def send_ark_daily_info_pic(bot: Bot, ev: Event):
    await bot.logger.info("开始执行[ark每日信息]")
    user_id = ev.at if ev.at else ev.user_id
    await bot.logger.info(f"[ark每日信息]QQ号: {user_id}")

    im = await draw_ark_daily_img(ev, bot.bot_id, user_id)
    await bot.send(im)
