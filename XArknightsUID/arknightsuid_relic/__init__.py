"""ark藏品 <名称>：查询集成战略收藏品（多主题适配）。"""
import json
import time
from pathlib import Path

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.render_utils import render_html
from ..utils.fuzzy import announce, match, send_choices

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
    # 价格按肉鸽各自显示，顶部不再合并
    return out


def _prts_file_url(fname: str) -> str:
    import hashlib
    from urllib.parse import quote

    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    return f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{quote(fname)}"


# 按上线时间（早→晚）排序
THEME_BY_TIME = [
    "刻俄柏的灰蕈迷境",
    "傀影与猩红孤钻",
    "水月与深蓝之树",
    "探索者的银凇止境",
    "萨卡兹的无终奇语",
    "岁的界园志异",
    "沉沦者的黑流树海",
]

THEMES = ("傀影与猩红孤钻", "水月与深蓝之树", "探索者的银凇止境",
          "萨卡兹的无终奇语", "岁的界园志异", "沉沦者的黑流树海", "刻俄柏的灰蕈迷境")
API = "https://m.prts.wiki/api.php"


async def _prts_get(params: dict) -> dict:
    import httpx

    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 XArknightsUID"}) as c:
        r = await c.get(API, params={**params, "format": "json", "formatversion": "2"})
        return r.json()


async def _fetch_theme_order() -> list[str]:
    """从 PRTS「集成战略」总览页实时取肉鸽列表（不缓存）"""
    try:
        from bs4 import BeautifulSoup

        d = await _prts_get({"action": "parse", "page": "集成战略", "prop": "text"})
        soup = BeautifulSoup(d["parse"]["text"], "lxml")
        found: list[str] = []
        for a in soup.find_all("a", href=True):
            t = " ".join(a.get_text(" ").split())
            if t in THEMES and t not in found:
                found.append(t)
        for t in THEMES:
            if t not in found:
                found.append(t)
        return found
    except Exception:
        return list(THEMES)


async def _prts_title(name: str) -> str:
    d = await _prts_get({"action": "query", "list": "allpages", "apprefix": name, "aplimit": 20})
    pages = [p["title"] for p in (d.get("query") or {}).get("allpages") or []]
    if not pages:
        return ""
    return name if name in pages else pages[0]


def _clean(text: str) -> str:
    import re

    text = re.sub(r"\[\d+\]", "", text or "")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


async def _prts_relic_names() -> list[str]:
    """从 PRTS「Category:收藏品」实时取全部藏品名（不缓存）"""
    names: list[str] = []
    cont: dict = {}
    try:
        while len(names) < 2000:
            params = {"action": "query", "list": "categorymembers",
                      "cmtitle": "Category:收藏品", "cmlimit": 500, **cont}
            d = await _prts_get(params)
            for m in (d.get("query") or {}).get("categorymembers") or []:
                t = m.get("title") or ""
                if t:
                    names.append(t)
            cont = d.get("continue") or {}
            if not cont:
                break
    except Exception:
        pass
    return list(dict.fromkeys(names))


async def _fetch_prts_detail(name: str) -> dict | None:
    """实时解析 PRTS 藏品页（不缓存文字）"""
    import re

    from bs4 import BeautifulSoup

    title = await _prts_title(name)
    if not title:
        return None
    d = await _prts_get({"action": "parse", "page": title, "prop": "text", "redirects": 1})
    if "error" in d:
        return None
    soup = BeautifulSoup(d["parse"]["text"], "lxml")

    rows = soup.find_all("tr")
    desc = ""
    themes: list[dict] = []
    cur = None

    def txt(cell) -> str:
        return " ".join(cell.get_text(" ").split())

    for i, tr in enumerate(rows):
        cells = tr.find_all(["th", "td"])
        if not cells:
            continue
        first_txt = txt(cells[0])

        # 描述行
        if first_txt == "描述" or any(txt(c) == "描述" for c in cells):
            nxt = rows[i + 1].find_all(["th", "td"]) if i + 1 < len(rows) else []
            if nxt:
                desc = txt(nxt[0])
            continue

        # 主题起始行：th colspan 大，文本以主题名开头
        matched = next((t for t in THEMES if first_txt.startswith(t)), None)
        if cells[0].name == "th" and matched:
            badge = first_txt[len(matched):].strip()
            badge = re.sub(r"\[\s*展\s*开\s*\]", "", badge).strip()
            cur = {"theme": matched, "badge": badge, "effect": "", "unlock": "", "note": "", "price": 0}
            themes.append(cur)
            continue

        if cur is None:
            continue

        row_text = " | ".join(txt(c) for c in cells)
        m = re.search(r"行商售价\s*(\d+)", row_text)
        if m:
            cur["price"] = int(m.group(1))
        for idx, c in enumerate(cells):
            key = txt(c)
            if key.startswith("效果") and "为" in key:
                # 表头混入「显示算法」说明：说明存起来，正文取下一行
                cur["legend"] = key
                if i + 1 < len(rows):
                    nxt = rows[i + 1].find_all(["th", "td"])
                    if nxt:
                        cur["effect"] = txt(nxt[0])
                continue
            if key.startswith("效果"):
                tail = key[len("效果"):].strip()
                if tail:
                    cur["effect"] = tail
                elif idx + 1 < len(cells):
                    cur["effect"] = txt(cells[idx + 1])
                elif i + 1 < len(rows):
                    nxt = rows[i + 1].find_all(["th", "td"])
                    if nxt:
                        cur["effect"] = txt(nxt[0])
            elif key.startswith("解锁方式"):
                if idx + 1 < len(cells) and txt(cells[idx + 1]):
                    cur["unlock"] = txt(cells[idx + 1])
                elif i + 1 < len(rows):
                    nxt = rows[i + 1].find_all(["th", "td"])
                    if nxt:
                        cur["unlock"] = txt(nxt[0])
            elif key.startswith("备注"):
                if idx + 1 < len(cells):
                    cur["note"] = txt(cells[idx + 1])

    # 清理公式噪声：显示算法块不是藏品效果，取下一行的真实效果
    def legend_suffix(effect: str, legend: str) -> str:
        """把人话里出现的符号换算成加算/乘算说明，追加到括号里"""
        parts: list[str] = []
        legend = legend.replace("；", ";")
        pairs = re.findall(r"(R\(%\)|R|\(%\))\s*为\s*([^;]+)", legend)
        for sym, meaning in pairs:
            meaning = " ".join(meaning.split())
            if sym in effect and meaning not in parts:
                parts.append(meaning)
        if not parts and "直接加算" in legend:
            parts.append("直接加算")
        return ("（" + "；".join(parts[:3]) + "）") if parts else ""

    for t in themes:
        lg = t.get("legend") or ""
        effect = t["effect"]
        effect = re.sub(r"R\(%\)", "", effect)
        effect = re.sub(r"\s+", " ", effect).strip()
        suffix = legend_suffix(effect, lg) if lg else ""
        if not suffix and re.search(r"\+\d+%", effect):
            suffix = "（直接加算）"
        t["effect"] = (effect + suffix).strip()
        t["effect"] = re.sub(r"\s+", " ", t["effect"]).strip()
        if "藏品符文" in t["effect"]:
            m = re.search(r"([^，；。]{4,40}?(?:\+\d+%|\-\d+%|\d+%))", t["effect"])
            t["effect"] = m.group(1) if m else ""

    # 按肉鸽上线时间排序
    rank = {n: i for i, n in enumerate(THEME_BY_TIME)}
    themes.sort(key=lambda x: -rank.get(x["theme"], 99))  # 上线时间倒序（最新在前）

    # 角标含义补全：行商售价存在 → 行商有售
    for t in themes:
        import re as _re

        _m = _re.search(r"行商\s*(\d+)", t.get("badge") or "")
        if _m and not t.get("price"):
            t["price"] = int(_m.group(1))
        t["badge"] = _re.sub(r"行商\s*\d+", "", t.get("badge") or "")
        t["badge"] = _re.sub(r"显示算法|\[\s*展\s*开\s*\]|\[\s*折\s*叠\s*\]", "", t["badge"])
        t["badge"] = _re.sub(r"\s*·\s*$", "", t["badge"].strip()).strip(" ·")
        if "不在" in t["badge"]:
            t["price"] = 0
        elif not t["price"] and "不在" not in t["badge"]:
            t["badge"] = (t["badge"] + " · 不在诡意行商出售").strip(" ·")

    icon = ""
    for im in soup.find_all("img"):
        src = im.get("src") or ""
        if "roguelike_topic_itempic" in src:
            icon = ("https:" + src) if src.startswith("//") else src
            break

    return {"title": title, "desc": desc, "themes": themes, "icon": icon}


async def _relic_icons_for(names: list[str]) -> dict:
    """为候选列表补图标：PRTS 页面首张藏品图"""
    import asyncio

    async def one(nm: str):
        try:
            d = await _fetch_prts_detail(nm)
            return nm, (d or {}).get("icon") or ""
        except Exception:
            return nm, ""

    pairs = await asyncio.gather(*[one(n) for n in names[:10]])
    return {k: v for k, v in pairs if v}


async def build_relic(name: str):
    # 1) 实时拉 PRTS（文字信息不缓存）
    detail = None
    try:
        detail = await _fetch_prts_detail(name)
    except Exception as e:
        logger.warning(f"[XArknightsUID·藏品] PRTS 拉取失败: {e}")

    local = None
    try:
        relics = _all_relics()
        exact = [r for r in relics if r["name"] == name]
        cands = exact or [r for r in relics if name in r["name"]]
        uniq: dict[str, dict] = {}
        for it in cands:
            uniq.setdefault(it["name"], it)
        if len(uniq) > 1 and not detail:
            lines = [f"匹配到 {len(uniq)} 个藏品，请发送更精确的名称："]
            lines += [f"· {nm}" for nm in list(uniq)[:10]]
            return "\n".join(lines)
        local = next(iter(uniq.values())) if uniq else None
    except Exception:
        local = None

    if not detail and not local:
        return f"没有找到藏品「{name}」"

    rel_name = (detail or {}).get("title") or (local or {}).get("name") or name
    icon = (detail or {}).get("icon") or ""
    if not icon and local and local.get("iconId"):
        icon = f"https://torappu.prts.wiki/assets/roguelike_topic_itempic/{local['iconId']}.png"

    themes = []
    for t in ((detail or {}).get("themes") or []):
        themes.append({
            "theme": t["theme"],
            "badge": t.get("badge") or "",
            "effect": t.get("effect") or "",
            "unlock": t.get("unlock") or "",
            "note": t.get("note") or "",
            "price": int(t.get("price") or 0),
        })

    if not themes and local:
        # PRTS 解析失败时回落本地数据
        relics = _all_relics()
        for g in [r for r in relics if r["name"] == rel_name]:
            themes.append({
                "theme": g["theme"],
                "badge": "行商有售" if (g.get("value") or 0) > 0 else "不在诡意行商出售",
                "effect": g.get("usage") or "",
                "unlock": g.get("obtain") or g.get("unlock") or "",
                "note": "",
            })

    ctx = {
        "name": rel_name,
        "icon": icon,
        "stone_icon": _prts_file_url("集成战略_道具_源石锭.png"),
        "desc": (detail or {}).get("desc") or (local or {}).get("description") or "",
        "badges": [{
            "k": {"NONE": "普通", "RARE": "稀有", "SUPER_RARE": "罕见"}.get((detail or {}).get("rarity") or "NONE", "普通"),
            "c": (detail or {}).get("rarity") or "NONE",
        }],
        "themes": themes,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "relic_card.html", ctx)


@sv_ark_relic.on_command(("藏品",))
async def send_relic(bot: Bot, ev: Event):
    name = (ev.text or "").strip()
    if not name:
        return await bot.send("用法：ark藏品 <名称>，例如 ark藏品 老近卫军")
    _names = await _prts_relic_names()
    if not _names:
        _names = [r["name"] for r in _all_relics()]
    raw_name = name
    _icons = {
        r["name"]: f"https://torappu.prts.wiki/assets/roguelike_topic_itempic/{r['iconId']}.png"
        for r in _all_relics() if r.get("iconId")
    }
    _res = await match(ev, name, "relic", _names, "选择藏品", _icons, _relic_icons_for)
    if _res is None:
        return
    if isinstance(_res, (bytes, bytearray)):
        return await send_choices(bot, _res, name)
    name = _res

    await announce(bot, raw_name, name)
    res = await build_relic(name)
    if isinstance(res, str):
        return await bot.send(res)
    await bot.send(res)
