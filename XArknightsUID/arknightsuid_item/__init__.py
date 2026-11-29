"""ark物品：全局检索藏品 / 加工品 / 自然物 / 概念体。"""
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.fuzzy import announce, match, send_choices

sv_ark_item = SV("ark物品", priority=4)
SV_NAME = "ark物品"


async def _all_names_and_icons() -> tuple[list[str], dict[str, str], dict[str, str]]:
    """汇总藏品与引擎配件（加工品/自然物/概念体）"""
    from ..arknightsuid_craft import _fetch_items
    from ..arknightsuid_relic import _all_relics, _prts_relic_names

    names: list[str] = []
    icons: dict[str, str] = {}
    tags: dict[str, str] = {}

    # 藏品
    try:
        relic_names = await _prts_relic_names()
        for n in relic_names:
            if n not in icons:
                names.append(n)
            tags.setdefault(n, "藏品")
        for r in _all_relics():
            if r.get("iconId"):
                icons[r["name"]] = (
                    "https://torappu.prts.wiki/assets/roguelike_topic_itempic/"
                    f"{r['iconId']}.png"
                )
    except Exception as e:
        logger.warning(f"[XArknightsUID·物品] 藏品列表失败: {e}")

    # 引擎配件
    try:
        craft = await _fetch_items()
        for n, it in craft.items():
            if n in names:
                continue
            names.append(n)
            if it.get("icon"):
                icons[n] = it["icon"]
            tags[n] = it.get("cat") or "配件"
    except Exception as e:
        logger.warning(f"[XArknightsUID·物品] 配件列表失败: {e}")

    return names, icons, tags


async def _icon_fetcher(missing: list[str]) -> dict[str, str]:
    from ..arknightsuid_relic import _relic_icons_for

    try:
        return await _relic_icons_for(missing)
    except Exception:
        return {}


async def build_item(name: str):
    """按名字自动决定用藏品卡还是配件卡"""
    from ..arknightsuid_craft import _fetch_items, build_craft
    from ..arknightsuid_relic import build_relic

    try:
        craft = await _fetch_items()
    except Exception:
        craft = {}
    if name in craft:
        return await build_craft(name, craft[name])
    return await build_relic(name)


async def _send_selected(bot: Bot, ev: Event):
    """给 arknightsuid_pick 调用的选择回调：ev.text 已是物品名"""
    name = (ev.text or "").strip()
    if not name:
        return
    try:
        img = await build_item(name)
    except Exception as e:
        logger.exception(f"[XArknightsUID·物品] 渲染失败: {e}")
        return await bot.send(f"「{name}」渲染失败，请重试")
    if isinstance(img, (bytes, bytearray)):
        await bot.send(img)
    else:
        await bot.send(str(img))


@sv_ark_item.on_command(("物品", "道具"))
async def send_item(bot: Bot, ev: Event):
    raw = (ev.text or "").strip()
    if not raw:
        return await bot.send(
            "用法：ark物品 名称（全局检索藏品/加工品/自然物/概念体）"
        )
    names, icons, tags = await _all_names_and_icons()
    if not names:
        return await bot.send("物品数据获取失败，请稍后再试")
    res = await match(ev, raw, "item", names, "选择物品", icons, _icon_fetcher, tags)
    if res is None:
        return
    if isinstance(res, (bytes, bytearray)):
        return await send_choices(bot, res, raw)
    await announce(bot, raw, res)
    try:
        img = await build_item(res)
    except Exception as e:
        logger.exception(f"[XArknightsUID·物品] 渲染失败: {e}")
        return await bot.send(f"「{res}」渲染失败，请重试")
    if isinstance(img, (bytes, bytearray)):
        await bot.send(img)
    else:
        await bot.send(str(img))
