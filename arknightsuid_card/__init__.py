import io

from PIL import Image
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV
from gsuid_core.utils.image.convert import convert_img

from .draw_ark_card import draw_ark_card

sv_ark_card = SV("ark卡片")

ERROR_NOT_BOUND = "请先绑定明日方舟UID再来查询哦~"


@sv_ark_card.on_command(
    ("卡片", "kp", "card"),
    block=True,
    to_ai="""查询自己明日方舟账号的综合信息卡片（博士等级、干员、理智等综合面板）。

当用户问「明日方舟卡片 / ark 卡片 / 我的方舟信息 / 我的明日方舟资料卡」时调用。
需绑定明日方舟 UID。

Args:
    text: 无需参数。
""",
)
async def send_ark_card_handler(bot: Bot, ev: Event):
    user_id = ev.at if ev.at else ev.user_id
    logger.info(f"[XArknightsUID] 收到卡片请求: QQ={user_id}")

    await bot.send("由于干员数量较多，渲染时间较长，请勿重复发送~")
    im = await draw_ark_card(user_id, ev.bot_id)
    if isinstance(im, str):
        await bot.send(im)
    else:
        await bot.send(im)
