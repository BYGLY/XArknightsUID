"""数字选择：30 秒内回复序号，继续执行原命令。"""
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.fuzzy import pick_index

sv_ark_pick = SV("ark选择", priority=1)

_NUMS = tuple(str(i) for i in range(1, 11))

TARGETS = {
    "wikishot": ("..arknightsuid_wikishot", "send_wiki_shots"),
    "artwork": ("..arknightsuid_artwork", "send_artwork"),
    "myop": ("..arknightsuid_myop", "send_myop"),
    "relic": ("..arknightsuid_relic", "send_relic"),
}


@sv_ark_pick.on_fullmatch(_NUMS)
async def ark_pick(bot: Bot, ev: Event):
    got = pick_index(ev, ev.text)
    if not got:
        return await bot.send("没有待选择的列表，或已超过 30 秒。请重新发送命令。")
    name, kind = got
    mod_path, func_name = TARGETS.get(kind, (None, None))
    if not mod_path:
        return await bot.send("内部错误：未知的选择类型")
    try:
        import importlib

        mod = importlib.import_module(mod_path, package=__package__)
        ev.text = name
        await getattr(mod, func_name)(bot, ev)
    except Exception as e:
        logger.exception(f"[XArknightsUID·选择] 执行失败: {e}")
        await bot.send(f"选择「{name}」后执行失败，请重试")
