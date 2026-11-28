"""ark搓玉 <合成玉数量> [模糊匹配的效率配置] —— HTML 渲染版"""
import hashlib
import math
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp

from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.render_cache import get_webp_b64
from ..arknightsuid_card.render_utils import render_html
from ..utils.reverse_card import render_reverse
from ..utils.liquid_glass import liquid_context

_META = {"uid": "", "server": "官服"}


async def _refresh_meta(ev) -> None:
    from ..utils.ark_api import ark_skd_api
    from ..utils.database.models import ArknightsBind, ArknightsUser

    try:
        uid = await ArknightsBind.get_uid_by_game(ev.user_id, ev.bot_id)
    except Exception:
        uid = None
    _META["uid"] = uid or ""
    _META["server"] = "官服"
    if not uid:
        return
    try:
        cred = await ArknightsUser.get_user_attr_by_uid(uid, "cred")
        token = await ArknightsUser.get_user_attr_by_uid(uid, "token")
        if cred and token:
            _META["server"] = await ark_skd_api.get_binding_channel(cred, token) or "官服"
    except Exception:
        pass


sv_jade = SV("ark搓玉", priority=3)

TEMPLATE_PATH = Path(__file__).parent / "templates"
TZ_CST = timezone(timedelta(hours=8))

JADE_PER_ORDER = 20
SHARD_PER_ORDER = 2
TRADE_HOURS_PER_ORDER = 2.0
FACTORY_HOURS_PER_SHARD = 1.0
RECIPES = (("固源岩", 2, 1600), ("装置", 1, 1000))

HELP = (
    "【搓玉计算】ark搓玉 <合成玉数量> [效率配置]\n\n"
    "效率配置可写 1~2 个贸易站、1~2 个制造站，顺序随意、自动匹配：\n"
    "  ark搓玉 2000 贸易1 30 贸易2 25 制造1 15 制造2 10\n"
    "  ark搓玉 2000 制造站2 10 贸易站1 30 制造1 15 贸2 25\n"
    "  ark搓玉 2000 贸易 30 制造 25        （单站）\n\n"
    "计算依据（罗德岛基建，均需 3 级站）：\n"
    "· 贸易站「开采协力 · 源石订单」：源石碎片×2 → 合成玉×20，基础 2:00:00\n"
    "· 制造站「源石材料」：固源岩×2 + 1600 龙门币 → 碎片×1（1:00:00）\n"
    "                    装置×1 + 1000 龙门币 → 碎片×1（1:00:00）\n\n"
    "效率按百分比填写，实际用时 = 基础用时 ÷ (1 + 效率)。\n"
    "多站并行：产能按 (1+效率) 求和折算。\n"
    "总用时 = 贸易站与制造站用时取较大值（边产碎片边交付订单）。\n\n"
    "反推模式：ark搓玉 <时间> <效率配置>，例如 ark搓玉 5天 贸易1 100 制造1 60\n"
    "可算出该时长内能搓出多少合成玉。\n\n"
    "充足模式：加「充足」表示源石碎片已备齐，只算贸易站。\n"
    "  ark搓玉 2000 充足 贸易1 100 贸易2 73"
)

_PAIR = re.compile(
    r"(贸易站|贸易|贸|制造站|制造|造)"
    r"\s*(?:站)?\s*([12])?(?!\d)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*%?"
)


def _item_url(name: str) -> str:
    fname = f"道具_带框_{name}.png"
    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    return f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{urllib.parse.quote(fname)}"


async def _icon(session: aiohttp.ClientSession, name: str, size: int = 160) -> str:
    try:
        return await get_webp_b64(session, _item_url(name), size)
    except Exception:
        return ""


def _to_rate(num: str) -> float:
    val = float(num)
    if val > 1:
        val /= 100
    return max(0.0, val)


def _parse_config(text: str):
    trade, factory = [], []
    for seq, m in enumerate(_PAIR.finditer(text), 1):
        word, idx, num = m.group(1), m.group(2), m.group(3)
        slot = int(idx) if idx else seq
        (trade if word.startswith("贸") else factory).append((slot, _to_rate(num)))
    # 没写的产线按基础效率（+0%）计算，不再直接报错
    trade.sort(key=lambda x: x[0])
    factory.sort(key=lambda x: x[0])
    trade_rates = [r for _, r in trade[:2]] or [0.0]
    factory_rates = [r for _, r in factory[:2]] or [0.0]
    return trade_rates, factory_rates


def _parallel_hours(count: int, base_hours: float, rates: list[float]) -> float:
    capacity = sum((1 + r) / base_hours for r in rates)
    return count / capacity if capacity > 0 else float("inf")


async def build_card(target: int, trade_rates: list[float], factory_rates: list[float], override: dict | None = None, stock: bool = False) -> bytes | None:
    orders = math.ceil(target / JADE_PER_ORDER)
    shards = orders * SHARD_PER_ORDER
    actual_jade = orders * JADE_PER_ORDER

    trade_hours = _parallel_hours(orders, TRADE_HOURS_PER_ORDER, trade_rates)
    factory_hours = _parallel_hours(shards, FACTORY_HOURS_PER_SHARD, factory_rates)
    factory_hours = 0.0 if stock else factory_hours
    total_hours = max(trade_hours, factory_hours)

    async with aiohttp.ClientSession() as session:
        icons = {
            "jade": await _icon(session, "合成玉"),
            "shard": await _icon(session, "源石碎片"),
            "rock": await _icon(session, "固源岩"),
            "device": await _icon(session, "装置"),
            "lmd": await _icon(session, "龙门币"),
        }

    recipes = []
    for name, per_shard, lmd_per_shard in RECIPES:
        recipes.append({
            "title": f"{name}方案",
            "icon": icons["rock"] if name == "固源岩" else icons["device"],
            "amount": f"{shards * per_shard:,}",
            "lmd": f"{shards * lmd_per_shard:,}",
        })

    ctx = {
        "target": f"{target:,}",
        "uid": _META["uid"],
        "server": _META["server"],
        "actual_jade": f"{actual_jade:,}",
        "orders": orders,
        "shards": shards,
        "icon_jade": icons["jade"],
        "icon_shard": icons["shard"],
        "icon_lmd": icons["lmd"],
        "trade_chips": [f"贸易站{i + 1} +{r * 100:.0f}%" for i, r in enumerate(trade_rates)],
        "factory_chips": [f"制造站{i + 1} +{r * 100:.0f}%" for i, r in enumerate(factory_rates)],
        "trade_stations": len(trade_rates),
        "stock": stock,
        "factory_stations": len(factory_rates),
        "trade_hours": f"{trade_hours:.1f}",
        "factory_hours": f"{factory_hours:.1f}",
        "trade_days": f"{trade_hours / 24:.2f}",
        "factory_days": f"{factory_hours / 24:.2f}",
        "trade_pct": round(trade_hours / total_hours * 100),
        "factory_pct": round(factory_hours / total_hours * 100),
        "trade_bottleneck": trade_hours >= factory_hours,
        "factory_bottleneck": factory_hours > trade_hours,
        "total_hours": f"{total_hours:.1f}",
        "total_days": f"{total_hours / 24:.2f}",
        "recipes": recipes,
        "generated": datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M"),
    }
    if override:
        ctx.update(override)
    ctx.update(liquid_context())
    return await render_html(TEMPLATE_PATH, "jade_card.html", ctx)


DURATION = re.compile(r"([\d.]+)\s*(天|d(?:ays?)?|小时|时|h(?:ours?)?)", re.I)


def parse_duration(text: str):
    m = DURATION.search(text)
    if not m:
        return None, text
    val = float(m.group(1))
    unit = m.group(2).lower()
    hours = val * 24 if unit.startswith("天") or unit.startswith("d") else val
    return hours, (text[:m.start()] + " " + text[m.end():])


def compute_reverse(hours: float, trade_rates, factory_rates, stock: bool = False):
    orders_by_trade = hours * sum((1 + r) / TRADE_HOURS_PER_ORDER for r in trade_rates)
    if stock:
        orders = int(orders_by_trade)
    else:
        shards_cap = hours * sum((1 + r) / FACTORY_HOURS_PER_SHARD for r in factory_rates)
        orders = int(min(orders_by_trade, shards_cap / SHARD_PER_ORDER))
    shards = orders * SHARD_PER_ORDER
    return {"orders": orders, "shards": shards, "jade": orders * JADE_PER_ORDER, "hours": hours}


async def _reverse(bot: Bot, hours: float, rest: str):
    stock = bool(re.search(r"充足|已备齐|够用", rest))
    if stock:
        rest = re.sub(r"充足|已备齐|够用", " ", rest)
    parsed = _parse_config(rest)
    if parsed is None:
        return await bot.send(
            "反推模式需要给出效率配置，例如：\n"
            "ark搓玉 5天 贸易1 100 贸易2 73 制造1 60 制造2 60"
        )
    rates_trade, rates_factory = parsed
    r = compute_reverse(hours, rates_trade, rates_factory, stock)
    span = f"{hours / 24:.2f} 天" if hours >= 24 else f"{hours:.1f} 小时"
    cfg = "、".join(f"贸易站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_trade)) if rates_trade != [0.0] else "贸易站未提供（+0%）"
    cfg += "、" + ("、".join(f"制造站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_factory)) if rates_factory != [0.0] else "制造站未提供（+0%）")
    shards = r["shards"]

    span_label = f"{hours / 24:.2f} 天" if hours >= 24 else f"{hours:.1f} 小时"
    override = {
        "trade_hours": f"{hours:.1f}",
        "factory_hours": f"{hours:.1f}",
        "trade_days": f"{hours / 24:.2f}",
        "factory_days": f"{hours / 24:.2f}",
        "trade_pct": 100,
        "factory_pct": 100,
        "trade_bottleneck": False,
        "factory_bottleneck": False,
        "total_hours": f"{hours:.1f}",
        "total_days": f"{hours / 24:.2f}",
        "trade_chips": [f"按 {span_label} 计算"] + [f"贸易站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_trade)],
    }
    try:
        img = await build_card(r["jade"], rates_trade, rates_factory, override=override, stock=stock)
    except Exception as e:
        bot.logger.error(f"[XArknightsUID·搓玉] 反推渲染失败: {e}")
        img = None
    if img:
        return await bot.send(img)

    await bot.send(
        f"已匹配配置：{cfg}\n"
        f"按 {span} 反推：\n"
        f"· 可完成源石订单 {r['orders']} 单\n"
        f"· 消耗源石碎片 {shards} 个\n"
        f"· 产出合成玉约 {r['jade']:,}\n"
        f"· 需要固源岩 {shards * 2:,} / 龙门币 {shards * 1600:,}（或装置 {shards:,} / 龙门币 {shards * 1000:,}）\n"
        f"（结果仅供参考）"
    )


@sv_jade.on_command(("搓玉",))
async def calc_jade(bot: Bot, ev: Event):
    await _refresh_meta(ev)
    text = (ev.text or "").strip()
    if not text:
        return await bot.send(HELP)

    hours, rest_probe = parse_duration(text)
    if hours is not None:
        return await _reverse(bot, hours, rest_probe)

    m = re.match(r"\s*([\d,]+(?:\.\d+)?)\s*(.*)$", text, re.S)
    if not m:
        return await bot.send(f"没有找到合成玉数量\n\n{HELP}")
    try:
        target = int(float(m.group(1).replace(",", "")))
    except ValueError:
        return await bot.send(f"合成玉数量不正确：{m.group(1)}\n\n{HELP}")
    if target <= 0:
        return await bot.send("合成玉数量必须大于 0")

    rest = m.group(2) or ""
    stock = bool(re.search(r"充足|已备齐|够用", rest))
    if stock:
        rest = re.sub(r"充足|已备齐|够用", " ", rest)

    parsed = _parse_config(rest)
    if parsed is None:
        return await bot.send(
            "效率配置没有匹配上，未进行计算。\n"
            "请按「贸易1 30 制造1 25」这样的写法给出（顺序随意，可到 2+2）。\n"
            "发送「ark搓玉」查看帮助。"
        )

    trade_rates, factory_rates = parsed
    config = "、".join(f"贸易站{i + 1} +{r * 100:.0f}%" for i, r in enumerate(trade_rates))
    config += "、" + "、".join(f"制造站{i + 1} +{r * 100:.0f}%" for i, r in enumerate(factory_rates))
    await bot.send(f"已匹配配置：{config}")

    try:
        img = await build_card(target, trade_rates, factory_rates, stock=stock)
    except Exception as e:
        bot.logger.error(f"[XArknightsUID·搓玉] 渲染失败: {e}")
        img = None
    if img:
        return await bot.send(img)

    # 渲染失败兜底为纯文本
    orders = math.ceil(target / JADE_PER_ORDER)
    shards = orders * SHARD_PER_ORDER
    trade_hours = _parallel_hours(orders, TRADE_HOURS_PER_ORDER, trade_rates)
    factory_hours = _parallel_hours(shards, FACTORY_HOURS_PER_SHARD, factory_rates)
    return await bot.send(
        f"【搓玉 {target} 合成玉】\n"
        f"订单 {orders} 单 · 碎片 {shards} 个\n"
        f"贸易站 {trade_hours:.1f} 小时（{trade_hours / 24:.2f} 天）\n"
        f"制造站 {factory_hours:.1f} 小时（{factory_hours / 24:.2f} 天）\n"
        f"合计 {max(trade_hours, factory_hours):.1f} 小时（{max(trade_hours, factory_hours) / 24:.2f} 天）\n"
        f"（结果仅供参考）"
    )
