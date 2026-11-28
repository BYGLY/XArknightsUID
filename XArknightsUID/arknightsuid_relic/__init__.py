"""ark藏品 <名称>：查询集成战略收藏品（多主题适配）。"""
import json
import time
from pathlib import Path

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.render_utils import render_html

sv_ark_relic = SV("ark藏品", priority=4)
TEMPLATE_DIR = Path(__file__).parent / "templates"

# 主题 ID → 显示名（数据里自动发现的主题都会带上）
THEME_CN = {
    "rogue_1": "傀影与猩红孤钻",
    "rogue_2": "水月与深蓝之树",
    "rogue_3": "探索者的银凇止境",
    "rogue_4": "萨卡兹的无终奇语",
    "rogue_5": "界园",
}
RARITY_CN = {"RARE": "稀有", "SUPER_RARE": "罕见", "NONE": "普通"}
TYPE_CN = {
    "HP": "目标生命", "GOLD": "源石锭", "EXP": "经验值", "SHIELD": "护盾",
    "RECRUIT_TICKET": "招募券", "UPGRADE_TICKET": "进阶券", "SQUAD_CAPACITY": "编队上限",
}
_CACHE: dict | None = None


def _data() -> dict:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    try:
        from gsuid_core.data_store import get_res_path

        p = get_res_path() / "ArknightsUID" / "resource" / "gamedata" / "roguelike_topic_table.json"
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"[XArknightsUID·藏品] 读取数据失败: {e}")
        raw = {}
    _CACHE = raw
    return raw


def _all_relics() -> list[dict]:
    raw = _data()
    out = []
    for topic, detail in (raw.get("details") or {}).items():
        for rid, item in (detail.get("items") or {}).items():
            if (item.get("type") or "") != "RELIC":
                continue
            out.append({
                "id": rid,
                "topic": topic,
                "theme": THEME_CN.get(topic, topic),
                "name": item.get("name") or rid,
                "description": item.get("description"),
                "usage": item.get("usage"),
                "obtain": item.get("obtainApproach"),
                "rarity": item.get("rarity") or "NONE",
                "subType": item.get("subType") or "NONE",
                "value": int(item.get("value") or 0),
                "canSacrifice": bool(item.get("canSacrifice")),
                "unlock": item.get("unlockCondDesc"),
                "iconId": item.get("iconId") or "",
                "sortId": item.get("sortId") or 0,
            })
    return out


def _badges(r: dict) -> list[dict]:
    out = [{"k": RARITY_CN.get(r["rarity"], "普通"), "c": r["rarity"]}]
    if r["subType"] == "CURSE":
        out.append({"k": "诅咒", "c": "CURSE"})
    if r["canSacrifice"]:
        out.append({"k": "可拆解", "c": "SAC"})
    if r["value"] > 0:
        out.append({"k": f"行商 {r['value']}源石锭", "c": "SHOP"})
    else:
        out.append({"k": "不可购买", "c": "NOSHOP"})
    return out


def _prts_file_url(fname: str) -> str:
    import hashlib
    from urllib.parse import quote

    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    return f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{quote(fname)}"


async def build_relic(name: str):
    relics = _all_relics()
    exact = [r for r in relics if r["name"] == name]
    cands = exact or [r for r in relics if name in r["name"]]
    if not cands:
        return f"没有找到藏品「{name}」"

    uniq: dict[str, list] = {}
    for item in cands:
        uniq.setdefault(item["name"], []).append(item)
    if len(uniq) > 1:
        lines = [f"匹配到 {len(uniq)} 个藏品，请发送更精确的名称："]
        for nm in list(uniq)[:10]:
            lines.append(f"· {nm}")
        return "\n".join(lines)

    rel_name = next(iter(uniq))
    group = sorted(uniq[rel_name], key=lambda r: -int(r.get("sortId") or 0))
    first = group[0]
    icon = ""
    if first.get("iconId"):
        icon = f"https://torappu.prts.wiki/assets/roguelike_topic_itempic/{first['iconId']}.png"

    ctx = {
        "name": rel_name,
        "icon": icon,
        "stone_icon": _prts_file_url("道具_源石锭.png"),
        "desc": first.get("description") or "",
        "badges": _badges(first),
        "themes": [
            {
                "theme": g["theme"],
                "usage": g.get("usage") or "",
                "obtain": g.get("obtain") or "",
                "unlock": g.get("unlock") or "",
                "value": g.get("value") or 0,
                "shop": "行商有售" if (g.get("value") or 0) > 0 else "不在诡意行商出售",
                "stone": f"https://torappu.prts.wiki/assets/roguelike_topic_itempic/rogue_{g['topic'].split('_')[-1]}_gold.png",
            }
            for g in group
        ],
        "generated": time.strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "relic_card.html", ctx)


@sv_ark_relic.on_command(("藏品",))
async def send_relic(bot: Bot, ev: Event):
    name = (ev.text or "").strip()
    if not name:
        return await bot.send("用法：ark藏品 <名称>，例如 ark藏品 老近卫军")
    res = await build_relic(name)
    if isinstance(res, str):
        return await bot.send(res)
    await bot.send(res)
