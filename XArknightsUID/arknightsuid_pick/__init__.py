"""数字选择：30 秒内直接回复序号，继续执行原命令。"""
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.fuzzy import has_any_pending, pick_index, pop_expired

sv_ark_pick = SV("ark选择", priority=1)

TARGETS = {
    "wikishot": ("..arknightsuid_wikishot", "send_wiki_shots"),
    "artwork": ("..arknightsuid_artwork", "send_artwork"),
    "myop": ("..arknightsuid_myop", "send_myop"),
    "relic": ("..arknightsuid_relic", "send_relic"),
    "item": ("..arknightsuid_item", "_send_selected"),
    "craft": ("..arknightsuid_craft", "_send_selected"),
}


async def _handle(bot: Bot, ev: Event, text: str):
    text = (text or "").strip()
    if not text.isdigit():
        return None
    # 没有待选列表时静默放行，不干扰其他对话
    if not has_any_pending(ev):
        if pop_expired(ev):
            return await bot.send("选择已超时（30 秒），请重新发送原命令。")
        return None
    got = pick_index(ev, text)
    if not got:
        return await bot.send("选择已过期，请重新发送命令。")
    name, kind = got
    mod_path, func_name = TARGETS.get(kind, (None, None))
    if not mod_path:
        return await bot.send("内部错误：未知的选择类型")
    try:
        import importlib

        mod = importlib.import_module(mod_path, package=__package__)
        ev.text = name
        func = getattr(mod, func_name)
        import inspect

        if inspect.iscoroutinefunction(func) and func_name.startswith("_send"):
            await func(bot, ev)
        else:
            await func(bot, ev)
    except Exception as e:
        logger.exception(f"[XArknightsUID·选择] 执行失败: {e}")
        await bot.send(f"选择「{name}」后执行失败，请重试")


@sv_ark_pick.on_message(prefix=False, block=False)
async def ark_pick_plain(bot: Bot, ev: Event):
    """直接回复 1/2/3… 选择（无需 ark 前缀）"""
    await _handle(bot, ev, ev.text or getattr(ev, "raw_text", "") or "")


@sv_ark_pick.on_command(("选择", "选"))
async def ark_pick_cmd(bot: Bot, ev: Event):
    """兼容写法：ark选择 2"""
    await _handle(bot, ev, ev.text or "")
