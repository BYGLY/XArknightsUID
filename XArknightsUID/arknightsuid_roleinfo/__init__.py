from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV
from gsuid_core.utils.database.api import get_uid

from ..utils.database.models import ArknightsBind, ArknightsJpBind
from .draw_roleinfo_card import get_role_img

sv_get_info = SV("ark查询信息")


@sv_get_info.on_command(("uid"))  # noqa: UP034
async def send_role_info(bot: Bot, ev: Event):
    if await ArknightsJpBind.is_current_jp(ev.user_id, ev.bot_id):
        return await bot.send(
            "当前 UID 为日服账号，该命令暂不支持日服数据；"
            "发送「ark切换uid <UID>」切换回国服后再使用"
        )
    uid = await get_uid(bot, ev, bind_model=ArknightsBind)
    if uid is None:
        return "你还没有绑定UID噢,请使用[ark绑定uid123]完成绑定!"

    await bot.logger.info("开始执行[ark查询信息]")
    await bot.send(await get_role_img(uid))
