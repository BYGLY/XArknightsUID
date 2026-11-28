from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.database.models import ArknightsBind, ArknightsJpBind
from .draw_gacha_image import draw_gacha_image
from .gacha import gacha

sv_ark_gacha = SV("ark十连")


@sv_ark_gacha.on_fullmatch("十连")
async def send_gacha_info(bot: Bot, ev: Event):
    user_id = ev.at if ev.at else ev.user_id
    if await ArknightsJpBind.is_current_jp(user_id, ev.bot_id):
        return await bot.send(
            "当前 UID 为日服账号，该命令暂不支持日服数据；"
            "发送「ark切换uid <UID>」切换回国服后再使用"
        )
    uid = await ArknightsBind.get_uid_by_game(user_id, ev.bot_id)
    if uid is None:
        return "你还没有绑定UID噢,请使用[ark绑定uid123]完成绑定!"

    await bot.logger.info(f"[ark十连] uid={uid} 开始模拟")
    try:
        char_get = await gacha(uid)
    except ValueError as e:
        return await bot.send(f"抽卡失败: {e}")
    except Exception as e:
        await bot.logger.exception(f"[ark十连] 抽卡异常: {e}")
        return await bot.send("抽卡失败了，请稍后再试")

    im = await draw_gacha_image(char_get, uid=uid)
    await bot.send(im)
