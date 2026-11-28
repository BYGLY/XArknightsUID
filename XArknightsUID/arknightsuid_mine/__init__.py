"""ark挖矿 <龙门币数量> [α|β] [效率配置] —— 龙门币产量计算（贸易站贵金属订单 + 制造站赤金）

数据来源 m.prts.wiki：
  贸易站「龙门商法 · 贵金属订单」
      1 级：赤金 2 → 1000 龙门币，2:24:00
      2 级：赤金 3 → 1500 龙门币，3:30:00
      3 级：赤金 4 → 2000 龙门币，4:36:00
  贵金属订单生成概率
      1 级：2 金 100%
      2 级：2 金 60% / 3 金 40%
      3 级：2 金 30% / 3 金 50% / 4 金 20%
      受技能影响（3 级）：α 级 15/30/55，β 级 5/10/85
  制造站「赤金」：1 块 / 1:12:00
"""
import hashlib
import math
import random
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.render_cache import get_webp_b64
from ..arknightsuid_card.render_utils import render_html
from ..utils.reverse_card import render_reverse
from ..utils.liquid_glass import liquid_context

sv_mine = SV("ark挖矿", priority=3)
TEMPLATE_PATH = Path(__file__).parent / "templates"
TZ_CST = timezone(timedelta(hours=8))

LMD_PER_GOLD = 500          # 标准订单：每块赤金固定 500 龙门币
LMD_PER_OP_E2 = 761409      # 一个 6★ 精二干员的总培养龙门币
GOLD_HOURS = 1.2            # 制造站 1 块赤金 1:12:00

# 各等级订单：赤金数 -> (龙门币, 基础小时)
ORDER_VALUE = {
    2: (1000, 2.4),
    3: (1500, 3.5),
    4: (2000, 4.6),
}
PROB = {
    1: {2: 1.0},
    2: {2: 0.6, 3: 0.4},
    3: {2: 0.30, 3: 0.50, 4: 0.20},
}
PROB_SKILL = {
    "常规": {2: 0.30, 3: 0.50, 4: 0.20},
    "α": {2: 0.15, 3: 0.30, 4: 0.55},
    "β": {2: 0.05, 3: 0.10, 4: 0.85},
    # 两名干员同驻叠加（wiki：α 级累计工作 3 小时、β 级 5 小时后达到该分布）
    "双α": {2: 0.13, 3: 0.22, 4: 0.65},
    "αβ": {2: 0.05, 3: 0.10, 4: 0.85},
}

HELP = (
    "【挖矿计算】ark挖矿 <龙门币数量> [α|β] [效率配置]\n\n"
    "默认按 3 级贸易站 + 常规订单概率计算；\n"
    "订单概率档：常规 / α / β / 双α / αβ（同驻叠加），如 ark挖矿 100000 双α ...\n"

    "效率配置写法与搓玉一致，顺序随意：\n"
    "  ark挖矿 100000 贸易1 30 贸易2 25 制造1 15 制造2 10\n"
    "  ark挖矿 100000 β 制造站2 10 贸易站1 30 制造1 15 贸2 25\n\n"
    "计算依据（罗德岛基建）：\n"
    "· 贵金属订单：2 赤金→1000（2:24）、3 赤金→1500（3:30）、4 赤金→2000（4:36）\n"
    "· 订单概率（3 级）：常规 30/50/20，α 15/30/55，β 5/10/85\n"
    "· 制造站赤金：1 块 / 1:12:00\n\n"
    "每块赤金固定换 500 龙门币，效率按百分比，多站并行按 (1+效率) 求和。\n"
    "总用时取贸易站与制造站中较慢的一侧；干员均为精二，特性 12 小时生效 / 12 小时失效。\n\n"
    "反推模式：ark挖矿 <时间> <效率配置>，例如 ark挖矿 5天 贸易1 100 制造1 60\n"
    "可算出该时长内能挖出多少龙门币。\n\n"
    "充足模式：加「充足」表示赤金已备齐，只算贸易站。\n"
    "  ark挖矿 100000 充足 贸易1 100 贸易2 73"
)

# 特殊订单干员：名称 -> 头像文件名
OPS = {
    "佩佩": "佩佩",
    "可露希尔": "可露希尔",
    "尤里卡": "U-Official",
    "但书": "但书",
    "龙舌兰": "龙舌兰",
}
OP_ALIAS = {"u-official": "尤里卡", "u official": "尤里卡"}

_PAIR = re.compile(
    r"(贸易站|贸易|贸|制造站|制造|造)"
    r"\s*(?:站)?\s*([12])?(?!\d)\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*%?"
)


def _item_url(name: str) -> str:
    fname = f"道具_带框_{name}.png"
    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    return f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{urllib.parse.quote(fname)}"


async def _avatar_icon(session, file_name: str, size: int = 120) -> str:
    """干员头像：优先走 PRTS 头像缓存（磁盘 + 内存），失败再直连"""
    from ..arknightsuid_card.prts_avatar import get_char_avatar_b64

    try:
        b64 = await get_char_avatar_b64(file_name, session, name=file_name)
        if b64:
            return b64
    except Exception as e:
        logger.warning(f"[XArknightsUID·挖矿] 头像缓存获取失败 {file_name}: {e}")

    fname = f"头像_{file_name}.png"
    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    url = f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{urllib.parse.quote(fname)}"
    try:
        return await get_webp_b64(session, url, size)
    except Exception as e:
        logger.warning(f"[XArknightsUID·挖矿] 头像直连失败 {file_name}: {e}")
        return ""


async def _icon(session, name: str, size: int = 160) -> str:
    try:
        return await get_webp_b64(session, _item_url(name), size)
    except Exception:
        return ""


def _to_rate(num: str) -> float:
    v = float(num)
    if v > 1:
        v /= 100
    return max(0.0, v)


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


def _parallel_hours(count: float, base_hours: float, rates: list[float]) -> float:
    cap = sum((1 + r) / base_hours for r in rates)
    return count / cap if cap > 0 else float("inf")


def _parse_ops(text: str) -> dict[str, int]:
    """解析「但书1」「龙舌兰2」这类写法，返回 {干员: 贸易站序号(1/2)}"""
    found: dict[str, int] = {}
    for name in list(OPS) + list(OP_ALIAS.values()):
        m = re.search(re.escape(name) + r"\s*([12])?", text)
        if not m:
            continue
        station = int(m.group(1)) if m.group(1) else 1
        found[name] = station
    return found


def _order_effect(gold: int, ops):
    """返回 (赤金消耗, 龙门币, 订单时间, 是否固定时间不受效率影响)"""
    base = gold                      # 原始订单档位（违约订单判定用）
    lmd, t = ORDER_VALUE[gold]
    fixed = False
    if "但书" in ops:
        if base == 2:       # 违约索赔·α：赤金+1，报酬+500
            gold, lmd = gold + 1, lmd + 500
        elif base == 3:     # 违约索赔·β：赤金+2，报酬+1000
            gold, lmd = gold + 2, lmd + 1000
    # 龙舌兰：仅对「原订单交付数 > 3」的赤金订单生效，违约订单不算
    if "龙舌兰" in ops and base == 4:
        lmd += 500
    if "可露希尔" in ops and base == 2:  # 特别订单：2 赤金 → 1200
        lmd = 1200
    if "佩佩" in ops and base == 4:      # 特别独占订单：0 赤金 / 1000 / 固定 4:30
        gold, lmd, t, fixed = 0, 1000, 4.5, True
    return gold, lmd, t, fixed


def _draw_order(prob: dict) -> int:
    """按概率随机抽一个订单档位（2/3/4 赤金）"""
    r = random.random()
    acc = 0.0
    for gold, p in prob.items():
        acc += p
        if r <= acc:
            return gold
    return max(prob)


def _station_effects(ops: dict[str, int], station: int) -> set[str]:
    return {n for n, st in ops.items() if st == station}


def _simulate_forward(target, rates_trade, rates_factory, prob, stock, ops):
    """双贸易站独立出单，按完成时间先后推进，直到累计龙门币达标。"""
    n = len(rates_trade)
    rates = [1 + r for r in rates_trade]
    clock = [0.0] * n
    pending = [_draw_order(prob) for _ in range(n)]
    lmd = gold = orders = 0
    while lmd < target:
        # 选最早完成的站
        idx = min(range(n), key=lambda i: clock[i] + ORDER_VALUE[pending[i]][1] / rates[i])
        on = int(clock[idx] // 12) % 2 == 0
        g, gain, t, fixed = _order_effect(pending[idx], _station_effects(ops, idx + 1) if on else set())
        dt = t if fixed else t / rates[idx]
        clock[idx] += dt
        lmd += gain
        gold += g
        orders += 1
        pending[idx] = _draw_order(prob)
    elapsed = max(clock)
    cap_factory = sum(1 + r for r in rates_factory)
    factory_h = 0.0 if stock else (gold * GOLD_HOURS / cap_factory if cap_factory else float("inf"))
    return {"orders": orders, "gold": gold, "lmd": lmd,
            "trade_h": elapsed, "factory_h": factory_h, "total_h": max(elapsed, factory_h)}


def _simulate_reverse(hours, rates_trade, rates_factory, prob, stock, ops):
    n = len(rates_trade)
    rates = [1 + r for r in rates_trade]
    clock = [0.0] * n
    pending = [_draw_order(prob) for _ in range(n)]
    lmd = gold = orders = 0
    active = [True] * n
    while any(active):
        cands = [(clock[i] + ORDER_VALUE[pending[i]][1] / rates[i], i) for i in range(n) if active[i]]
        if not cands:
            break
        _, idx = min(cands)
        on = int(clock[idx] // 12) % 2 == 0
        g, gain, t, fixed = _order_effect(pending[idx], _station_effects(ops, idx + 1) if on else set())
        dt = t if fixed else t / rates[idx]
        if clock[idx] + dt > hours:
            active[idx] = False
            continue
        clock[idx] += dt
        lmd += gain
        gold += g
        orders += 1
        pending[idx] = _draw_order(prob)
    cap_factory = sum(1 + r for r in rates_factory)
    if not stock and cap_factory:
        gold_cap = hours * cap_factory / GOLD_HOURS
        if gold > gold_cap:
            ratio = gold_cap / gold if gold else 1
            orders = int(orders * ratio)
            lmd = int(orders * LMD_PER_GOLD)
            gold = int(gold * ratio)
    return {"orders": orders, "gold": gold, "lmd": lmd, "hours": hours}


def compute(target: int, rates_trade: list[float], rates_factory: list[float], tier: str = "常规", stock: bool = False, ops: dict[str, int] | None = None):
    prob = PROB_SKILL.get(tier, PROB_SKILL["常规"])
    e_lmd = sum(p * ORDER_VALUE[g][0] for g, p in prob.items())
    e_gold = sum(p * g for g, p in prob.items())
    e_time = sum(p * ORDER_VALUE[g][1] for g, p in prob.items())

    trials = 400
    acc = {"orders": 0.0, "gold": 0.0, "trade_h": 0.0, "factory_h": 0.0}
    lmd_sum = 0.0
    for _ in range(trials):
        r = _simulate_forward(target, rates_trade, rates_factory, prob, stock, ops or {})
        for k in acc:
            acc[k] += r[k]
        lmd_sum += r["lmd"]
    return {
        "orders": round(acc["orders"] / trials),
        "gold": round(acc["gold"] / trials),
        "e_lmd": (lmd_sum / trials) / (acc["orders"] / trials) if acc["orders"] else e_lmd,
        "e_gold": e_gold,
        "e_time": e_time,
        "trade_h": acc["trade_h"] / trials,
        "factory_h": acc["factory_h"] / trials,
        "total_h": max(acc["trade_h"], acc["factory_h"]) / trials,
    }


async def build_card(target: int, rates_trade, rates_factory, tier: str, stock: bool = False, override: dict | None = None, ops: dict[str, int] | None = None) -> bytes | None:
    ops = ops or {}
    r = compute(target, rates_trade, rates_factory, tier, stock, ops)
    async with aiohttp.ClientSession() as session:
        icons = {
            "lmd": await _icon(session, "龙门币"),
            "gold": await _icon(session, "赤金"),
        }
        op_avatars = []
        for name, st in ops.items():
            img = ""
            try:
                img = await _avatar_icon(session, OPS[name], 120)
            except Exception as e:
                logger.warning(f"[XArknightsUID·挖矿] 头像异常 {name}: {e}")
            if not img:
                logger.warning(f"[XArknightsUID·挖矿] 头像为空 {name}（{OPS[name]}）")
                img = icons["gold"]      # 兜底：至少显示赤金图标，不留空
            op_avatars.append({"img": img, "label": f"贸易{st}"})
    total = r["total_h"]
    ctx = {
        "uid": _META["uid"],
        "server": _META["server"],
        "target": f"{target:,}",
        "op_count": f"{target / LMD_PER_OP_E2:.2f}",
        "orders": r["orders"],
        "gold": r["gold"],
        "avg_lmd": f"{r['e_lmd']:,.0f}",
        "icon_lmd": icons["lmd"],
        "icon_gold": icons["gold"],
        "icon_order": icons["gold"],
        "mode_label": f"订单概率 · {tier}" + ("　赤金充足模式" if stock else ""),
        "trade_chips": [f"贸易站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_trade)],
        "factory_chips": [f"制造站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_factory)],
        "trade_stations": len(rates_trade),
        "factory_stations": len(rates_factory),
        "trade_hours": f"{r['trade_h']:.1f}",
        "factory_hours": f"{r['factory_h']:.1f}",
        "trade_days": f"{r['trade_h'] / 24:.2f}",
        "factory_days": f"{r['factory_h'] / 24:.2f}",
        "trade_pct": round(r["trade_h"] / total * 100),
        "factory_pct": round(r["factory_h"] / total * 100) if not stock else 0,
        "trade_bottleneck": r["trade_h"] >= r["factory_h"],
        "factory_bottleneck": r["factory_h"] > r["trade_h"],
        "total_hours": f"{total:.1f}",
        "total_days": f"{total / 24:.2f}",
        "trade_level": 3,
        "prob_text": " / ".join(f"{g} 赤金 {p * 100:.0f}%" for g, p in PROB_SKILL[tier].items()),
        "stock": stock,
        "op_avatars": [a for a in op_avatars if a.get("img")],
        "op_names": "、".join(f"{n}{s_}号站" for n, s_ in ops.items()),
        "generated": datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M"),
    }
    if override:
        ctx.update(override)
    ctx.update(liquid_context())
    return await render_html(TEMPLATE_PATH, "mine_card.html", ctx)


DURATION = re.compile(r"([\d.]+)\s*(天|d(?:ays?)?|小时|时|h(?:ours?)?)", re.I)


def parse_duration(text: str):
    """从文本里解析时长，返回 (小时数, 剩余文本)"""
    m = DURATION.search(text)
    if not m:
        return None, text
    val = float(m.group(1))
    unit = m.group(2).lower()
    hours = val * 24 if unit.startswith("天") or unit.startswith("d") else val
    return hours, (text[:m.start()] + " " + text[m.end():])


def compute_reverse(hours: float, rates_trade, rates_factory, tier: str = "常规", stock: bool = False, ops: dict[str, int] | None = None):
    prob = PROB_SKILL[tier]
    e_lmd = sum(p * ORDER_VALUE[g][0] for g, p in prob.items())
    e_gold = sum(p * g for g, p in prob.items())
    e_time = sum(p * ORDER_VALUE[g][1] for g, p in prob.items())

    trials = 400
    acc = {"orders": 0.0, "gold": 0.0, "lmd": 0.0}
    for _ in range(trials):
        r = _simulate_reverse(hours, rates_trade, rates_factory, prob, stock, ops or {})
        for k in acc:
            acc[k] += r[k]
    return {
        "orders": round(acc["orders"] / trials),
        "gold": round(acc["gold"] / trials),
        "lmd": round(acc["lmd"] / trials),
        "e_lmd": e_lmd, "e_gold": e_gold, "e_time": e_time, "hours": hours,
    }


def _fallback_text(target, rates_trade, rates_factory, tier, stock=False) -> str:
    r = compute(target, rates_trade, rates_factory, tier, stock)
    lines = [
        f"【挖矿 {target:,} 龙门币】",
        f"订单 {r['orders']} 单 · 赤金 {r['gold']} 块 · 单均 {r['e_lmd']:.0f}",
        f"贸易站 {r['trade_h']:.1f} 小时（{r['trade_h'] / 24:.2f} 天）",
    ]
    if stock:
        lines.append("制造站 赤金已备齐（0 小时）")
    else:
        lines.append(f"制造站 {r['factory_h']:.1f} 小时（{r['factory_h'] / 24:.2f} 天）")
    lines.append(f"合计 {r['total_h']:.1f} 小时（{r['total_h'] / 24:.2f} 天）")
    lines.append(f"（3 级贸易站 · {tier}概率 · 赤金 1 块/1:12:00；干员均为精二；结果仅供参考）")
    return "\n".join(lines)


async def _reverse(bot: Bot, hours: float, rest: str):
    stock = bool(re.search(r"充足|已备齐|够用", rest))
    if stock:
        rest = re.sub(r"充足|已备齐|够用", " ", rest)
    ops = _parse_ops(rest)
    for name in list(OPS) + list(OP_ALIAS.values()):
        rest = re.sub(re.escape(name) + r"\s*[12]?", " ", rest)
    tier = "常规"
    if re.search(r"双\s*α|α\s*α", rest):
        tier, rest = "双α", re.sub(r"双\s*α|α\s*α", " ", rest)
    elif re.search(r"α\s*β", rest):
        tier, rest = "αβ", re.sub(r"α\s*β", " ", rest)
    elif re.search(r"β", rest):
        tier, rest = "β", rest.replace("β", " ")
    elif re.search(r"α", rest):
        tier, rest = "α", rest.replace("α", " ")

    parsed = _parse_config(rest)
    if parsed is None:
        return await bot.send(
            "反推模式需要给出效率配置，例如：\n"
            "ark挖矿 5天 贸易1 100 贸易2 73 制造1 60 制造2 60"
        )
    rates_trade, rates_factory = parsed
    r = compute_reverse(hours, rates_trade, rates_factory, tier, stock, ops)
    span = f"{hours / 24:.2f} 天" if hours >= 24 else f"{hours:.1f} 小时"
    cfg = "、".join(f"贸易站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_trade)) if rates_trade != [0.0] else "贸易站未提供（+0%）"
    cfg += "、" + ("、".join(f"制造站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_factory)) if rates_factory != [0.0] else "制造站未提供（+0%）")
    span_label = f"{hours / 24:.2f} 天" if hours >= 24 else f"{hours:.1f} 小时"
    override = {
        "mode_label": f"按 {span_label} 计算 · {tier}",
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
    }
    try:
        img = await build_card(r["lmd"], rates_trade, rates_factory, tier, stock=stock, override=override, ops=ops)
    except Exception as e:
        bot.logger.error(f"[XArknightsUID·挖矿] 反推渲染失败: {e}")
        img = None
    if img:
        return await bot.send(img)

    await bot.send(
        f"已匹配配置：{cfg}（订单概率 {tier}）\n"
        f"按 {span} 反推：\n"
        f"· 可完成订单 {r['orders']} 单\n"
        f"· 消耗赤金 {r['gold']} 块\n"
        f"· 产出龙门币约 {r['lmd']:,}\n"
        f"（结果仅供参考）"
    )


@sv_mine.on_command(("挖矿",))
async def calc_mine(bot: Bot, ev: Event):
    await _refresh_meta(ev)
    text = (ev.text or "").strip()
    if not text:
        return await bot.send(HELP)

    hours, rest_probe = parse_duration(text)
    if hours is not None:
        return await _reverse(bot, hours, rest_probe)

    m = re.match(r"\s*([\d,]+(?:\.\d+)?)\s*(.*)$", text, re.S)
    if not m:
        return await bot.send(f"没有找到龙门币数量\n\n{HELP}")
    try:
        target = int(float(m.group(1).replace(",", "")))
    except ValueError:
        return await bot.send(f"龙门币数量不正确：{m.group(1)}\n\n{HELP}")
    if target <= 0:
        return await bot.send("龙门币数量必须大于 0")

    rest = m.group(2) or ""

    stock = bool(re.search(r"充足|已备齐|够用", rest))
    if stock:
        rest = re.sub(r"充足|已备齐|够用", " ", rest)

    ops = _parse_ops(rest)
    for name in list(OPS) + list(OP_ALIAS.values()):
        rest = re.sub(re.escape(name) + r"\s*[12]?", " ", rest)

    tier = "常规"
    # 双 α / α+β 叠加优先匹配，避免被单 α、β 抢先
    if re.search(r"双\s*α|α\s*α|(?<![a-zA-Z])aa(?![a-zA-Z])", rest, re.I):
        tier = "双α"
        rest = re.sub(r"双\s*α|α\s*α|(?<![a-zA-Z])aa(?![a-zA-Z])", " ", rest, flags=re.I)
    elif re.search(r"α\s*β|(?<![a-zA-Z])ab(?![a-zA-Z])", rest, re.I):
        tier = "αβ"
        rest = re.sub(r"α\s*β|(?<![a-zA-Z])ab(?![a-zA-Z])", " ", rest, flags=re.I)
    elif re.search(r"(?<![a-zA-Z])β|beta", rest, re.I):
        tier = "β"
        rest = re.sub(r"(?<![a-zA-Z])β|beta", " ", rest, flags=re.I)
    elif re.search(r"(?<![a-zA-Z])α|alpha", rest, re.I):
        tier = "α"
        rest = re.sub(r"(?<![a-zA-Z])α|alpha", " ", rest, flags=re.I)

    parsed = _parse_config(rest)
    if parsed is None:
        return await bot.send(
            "效率配置没有匹配上，未进行计算。\n"
            "请按「贸易1 30 制造1 25」这样的写法给出（顺序随意，可到 2+2）。\n"
            "发送「ark挖矿」查看帮助。"
        )

    rates_trade, rates_factory = parsed
    config = "、".join(f"贸易站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_trade))
    config += "、" + "、".join(f"制造站{i + 1} +{x * 100:.0f}%" for i, x in enumerate(rates_factory))
    op_text = "，特殊干员：" + "、".join(f"{n}（{s_}号站）" for n, s_ in ops.items()) if ops else ""
    await bot.send(f"已匹配配置：{config}（订单概率 {tier}{'，赤金已备齐' if stock else ''}{op_text}）")

    try:
        img = await build_card(target, rates_trade, rates_factory, tier, stock)
    except Exception as e:
        bot.logger.error(f"[XArknightsUID·挖矿] 渲染失败: {e}")
        img = None
    if img:
        return await bot.send(img)
    return await bot.send(_fallback_text(target, rates_trade, rates_factory, tier, stock))
