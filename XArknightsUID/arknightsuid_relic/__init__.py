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


_KW_COLORS = [
    ("自然回复技能的技力恢复", "#ddb18d"),
    ("可同时部署人数", "#ff4750"),
    ("战斗获得的指挥经验", "#a22eff"),
    ("初始部署费用", "#c74900"),
    ("可携带干员", "#ddff14"),
    ("目标生命上限", "#4a8cff"),
    ("目标生命", "#8fd2ff"),
    ("攻击速度", "#f5b8f3"),
    ("护盾值", "#bdfeff"),
    ("物理伤害", "#daff52"),
    ("法术伤害", "#9cc700"),
    ("源石锭", "#009e0d"),
    ("生命值", "#ff9db0"),
    ("攻击力", "#ff5a5a"),
    ("技力", "#c187d4"),
    ("希望", "#ffb066"),
]


def _colorize(text: str) -> str:
    """HTML 转义 + 关键词上色 + 保留换行"""
    import html as _html

    t = _html.escape(text or "")
    for i, (kw, color) in enumerate(_KW_COLORS):
        token = f"\x00K{i}\x00"
        t = t.replace(kw, token)
    for i, (kw, color) in enumerate(_KW_COLORS):
        t = t.replace(f"\x00K{i}\x00", f'<b style="color:{color};font-weight:700">{kw}</b>')
    t = t.replace("\n", "<br>")
    return t


async def _fetch_prts_detail(name: str) -> dict | None:
    """实时解析 PRTS 藏品页：描述 + 各主题的全部字段与角标（不缓存文字）"""
    import re

    from bs4 import BeautifulSoup

    title = await _prts_title(name)
    if not title:
        return None
    d = await _prts_get({"action": "parse", "page": title, "prop": "text|categories", "redirects": 1})
    if "error" in d:
        return None
    soup = BeautifulSoup(d["parse"]["text"], "lxml")
    # 去掉隐藏的 tooltip（display:none），它们会让备注混入大段术语说明
    for el in soup.find_all(attrs={"style": re.compile(r"display\s*:\s*none")}):
        el.decompose()

    def txt(cell) -> str:
        return " ".join(cell.get_text(" ").split())

    def txt_rich(cell) -> str:
        """按 <br> 保留换行、去掉空行、行内空格规整"""
        parts = []
        for el in cell.descendants:
            name = getattr(el, "name", None)
            if name == "br":
                parts.append("\n")
            elif isinstance(el, str):
                parts.append(str(el))
        lines = [" ".join(ln.split()) for ln in "".join(parts).split("\n")]
        lines = [ln for ln in lines if ln]
        return "\n".join(lines)

    def txt_lines(cell) -> str:
        """保留换行：用于效果/备注这类多行内容"""
        lines = []
        for ln in cell.get_text("\n").split("\n"):
            ln = " ".join(ln.split())
            if ln:
                lines.append(ln)
        return "\n".join(lines)

    # 角标分隔：这些前缀开始新的一条角标/说明
    BADGE_SPLIT = re.compile(r"(?=不可于)|(?=不在)|(?=一次性)|(?=可计数)|(?=仅在)|(?=可能有)|(?=有概率)|(?=【内容拓展)")

    def badges_from_th(th) -> tuple[str, list[str]]:
        """返回 (主题名, 角标列表)：按 span.multi-relic-theme-badge 逐个解析"""
        name_el = th.select_one("span.multi-relic-theme-name")
        theme_name = " ".join(name_el.get_text(" ").split()) if name_el else ""
        if not theme_name:
            theme_name = " ".join(th.get_text(" ").split())
            for t in THEMES:
                if theme_name.startswith(t):
                    theme_name = t
                    break
        outs: list[str] = []
        for tag in th.select("span.mc-tooltips"):
            tip = tag.select_one("span[data-trigger]")
            vis = tag.select_one("span:not([data-trigger])")
            txt = " ".join(((tip or tag).get_text(" ")).split())
            txt = re.sub(r"\[\s*展\s*开\s*\]|显示算法", "", txt).strip()
            if txt and txt not in outs:
                outs.append(txt)
        return theme_name, outs

    def split_badges(text: str) -> list[str]:
        out = []
        for part in BADGE_SPLIT.split(text or ""):
            part = re.sub(r"\[\s*展\s*开\s*\]|显示算法", "", part).strip()
            if part and part not in out:
                out.append(part)
        return out

    rows = soup.find_all("tr")
    desc = ""
    icon = ""
    notes: list[str] = []
    themes: list[dict] = []
    cur = None
    i = 0
    while i < len(rows):
        cells = rows[i].find_all(["th", "td"])
        if not cells:
            i += 1
            continue
        c0 = cells[0]
        head = txt(c0)

        # 图标
        if not icon:
            for im in cells[0].find_all("img"):
                src = im.get("src") or ""
                if "roguelike_topic_itempic" in src:
                    icon = ("https:" + src) if src.startswith("//") else src
                    break

        # 描述
        if head == "描述" or any(txt(c) == "描述" for c in cells):
            nxt = rows[i + 1].find_all(["th", "td"]) if i + 1 < len(rows) else []
            if nxt:
                desc = txt_rich(nxt[0])
            i += 2
            continue

        # 主题起始
        name_el0 = c0.select_one("span.multi-relic-theme-name") if c0.name == "th" else None
        matched = None
        if name_el0:
            nm = " ".join(name_el0.get_text(" ").split())
            matched = next((t for t in THEMES if t in nm or nm in t), None)
        if matched is None:
            matched = next((t for t in THEMES if head.startswith(t)), None)
        if c0.name == "th" and matched:
            tname, blist = badges_from_th(c0)
            matched = tname if tname in THEMES else matched
            cur = {"theme": matched, "badges": blist or split_badges(head[len(matched):].strip()), "fields": [], "price": 0}
            themes.append(cur)
            # 行商售价在后续行的 td 里
            for j in (i, i + 1, i + 2):
                if j >= len(rows):
                    break
                for c in rows[j].find_all(["th", "td"]):
                    m = re.search(r"行商售价\s*(\d+)", txt(c))
                    if m:
                        cur["price"] = int(m.group(1))
                        break
                if cur["price"]:
                    break
            i += 1
            continue

        if cur is None:
            i += 1
            continue

        # 任意字段：行内任意 th 作为标签，取其后 td 或下一行首格作为值
        for idx, cell in enumerate(cells):
            if cell.name != "th":
                continue
            raw_label = re.sub(r"\[\s*展\s*开\s*\]|显示算法", "", txt(cell)).strip()
            # PRTS 会把公式塞进「效果」表头，标签只保留标准字段名
            label = raw_label
            for known in ("效果", "解锁方式", "获取条件", "备注", "行商售价", "描述"):
                if raw_label.startswith(known):
                    label = known
                    break
            if not label or label in ("描述",):
                continue
            value = ""
            if idx + 1 < len(cells) and cells[idx + 1].name == "td":
                value = txt_rich(cells[idx + 1])
            if not value and i + 1 < len(rows):
                nxt = rows[i + 1].find_all(["th", "td"])
                if nxt and nxt[0].name == "td":
                    value = txt_rich(nxt[0])
            value = re.sub(r"R\(%\)", "", value)
            # 只在语义边界换行，避免被行内标签切碎
            value = re.sub(r"\s*(?=难度\s*\d)", "\n", value)
            value = re.sub(r"\n{2,}", "\n", value)
            value = re.sub(r"\s*(?=(?:立即|在|当|若|每|拥有|获得|该)[^，。；]{0,6}(?:时|后|中))", "\n", value) if False else value
            value = value.strip()
            if "藏品符文" in value:
                value = ""
            if value and re.search(r"\+\d+%", value):
                value += "（直接加算）"
            if label == "备注" and value:
                # 页面末尾的备注属于全局，不并入最后一个主题
                import re as _re

                colored = _colorize(value)
                parts = _re.split(r"(?=(?:" + "|".join(THEMES) + r")\s*[：:])", colored)
                for part in parts:
                    part = part.strip()
                    if part and part not in notes:
                        notes.append(part)
            elif value and label and label not in [f["k"] for f in cur["fields"]]:
                cur["fields"].append({"k": label, "v": value, "v_html": _colorize(value)})
        i += 1

    # 稀有度：PRTS 分类 or 售价档位
    rarity = ""
    for c in ((d.get("parse") or {}).get("categories") or []):
        cat = c.get("category") or ""
        if "稀有度为" in cat:
            if "SUPER_RARE" in cat:
                rarity = "SUPER_RARE"
            elif "RARE" in cat:
                rarity = "RARE"
            else:
                rarity = "NONE"
            break
    prices = [t["price"] for t in themes if t.get("price")]
    if rarity == "NONE" and prices:
        p = max(prices)
        rarity = "RARE" if 10 <= p < 15 else ("SUPER_RARE" if p >= 15 else "NONE")
    rarity = rarity or "NONE"
    # 总结效果：所有主题效果完全一致时才给
    effects = []
    for t in themes:
        eff = next((x["v"] for x in (t.get("fields") or []) if x["k"] == "效果"), "")
        if eff:
            effects.append(eff)
    summary = effects[0] if len(effects) >= 2 and len(set(effects)) == 1 else ""

    # 价格显示规则：
    #   带「不在诡意行商出售」的主题不显示价格，
    #   例外：沉沦者的黑流树海即便不卖也显示价格；
    #   其它主题若缺价格，用本藏品已知售价兜底
    base_price = max(prices) if prices else 0
    for t in themes:
        badge_txt = " ".join(t.get("badges") or [])
        noshop = "不在诡意行商" in badge_txt
        p = t.get("price") or 0
        if noshop and t["theme"] != "沉沦者的黑流树海":
            t["noshop"] = True
            t["show_price"] = False
            p = 0
        else:
            p = p or base_price
            t["show_price"] = p > 0
        t["price"] = p
        t["tier"] = "low" if p < 10 else ("mid" if p < 15 else "high")

    return {"title": title, "desc": desc, "themes": themes, "icon": icon, "rarity": rarity,
            "notes": notes, "summary": summary}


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
            "badges": t.get("badges") or [],
            "fields": t.get("fields") or [],
            "price": int(t.get("price") or 0),
            "show_price": bool(t.get("show_price", int(t.get("price") or 0) > 0)),
            "noshop": bool(t.get("noshop")),
            "tier": t.get("tier") or "low",
        })

    if not themes and local:
        # PRTS 解析失败时回落本地数据
        relics = _all_relics()
        for g in [r for r in relics if r["name"] == rel_name]:
            fields = []
            if g.get("usage"):
                fields.append({"k": "效果", "v": g["usage"]})
            if g.get("obtain") or g.get("unlock"):
                fields.append({"k": "获取条件", "v": g.get("obtain") or g.get("unlock") or ""})
            themes.append({
                "theme": g["theme"],
                "badges": ["行商有售"] if (g.get("value") or 0) > 0 else ["不在诡意行商出售"],
                "fields": fields,
                "price": int(g.get("value") or 0),
                "tier": "low" if (g.get("value") or 0) < 10 else ("mid" if (g.get("value") or 0) < 15 else "high"),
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
        "notes": (detail or {}).get("notes") or [],
        "summary_html": _colorize((detail or {}).get("summary") or ""),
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
