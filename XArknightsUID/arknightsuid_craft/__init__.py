"""ark加工品 / ark自然物 / ark概念体：查询沉沦者的黑流树海·引擎配件。"""
import time
from pathlib import Path

import httpx
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.render_utils import render_html
from ..utils.fuzzy import announce, match, send_choices

sv_ark_craft = SV("ark加工品", priority=4)
TEMPLATE_DIR = Path(__file__).parent / "templates"
API = "https://m.prts.wiki/api.php"
PAGE = "沉沦者的黑流树海/引擎配件目录"
CATS = {"加工品", "自然物", "概念体", "零件"}


def _colorize(text: str) -> str:
    import html as _html
    import re

    t = _html.escape(text or "")
    for kw, color in (("源石锭", "#009e0d"), ("攻击力", "#ff5a5a"), ("防御力", "#bdfeff"),
                      ("生命值", "#ff9db0"), ("技力", "#c187d4"), ("希望", "#ffb066")):
        t = t.replace(kw, f'<b style="color:{color};font-weight:700">{kw}</b>')
    return re.sub(r"\n{2,}", "\n", t).replace("\n", "<br>")


async def _fetch_items() -> dict[str, dict]:
    """实时解析页面（每个表格 = 一件配件）"""
    import re

    import httpx
    from bs4 import BeautifulSoup

    async with httpx.AsyncClient(timeout=40, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 XArknightsUID"}) as c:
        d = await c.get(API, params={"action": "parse", "page": PAGE, "prop": "text",
                                     "format": "json", "formatversion": "2", "redirects": 1})
        data = d.json()
    if "error" in data:
        return {}
    soup = BeautifulSoup(data["parse"]["text"], "lxml")
    # 注意：不要删除 display:none 的 tooltip —— 获取方式就藏在这些 tooltip 里

    items: dict[str, dict] = {}
    cat = ""
    for node in soup.find_all(["h2", "table"]):
        if node.name == "h2":
            txt = " ".join(node.get_text(" ").split())
            if txt in ("加工品", "自然物", "概念体"):
                cat = txt
            continue
        if cat not in ("加工品", "自然物", "概念体"):
            continue
        rows = node.find_all("tr")
        if len(rows) < 3:
            continue
        # 名称行：第一行第二个 th
        ths = rows[0].find_all("th")
        if len(ths) < 2:
            continue
        head = " ".join(ths[1].get_text(" ").split())
        m = re.match(r"(\S+?)(?:\s+|$)", head)
        name = m.group(1) if m else head
        obtain = head[len(name):].strip()
        if not name or len(name) > 12:
            continue
        # 图标
        icon = ""
        for im in node.find_all("img"):
            alt = im.get("alt") or ""
            src = im.get("src") or ""
            if alt == name and src:
                icon = ("https:" + src) if src.startswith("//") else src
                break
        # 售价 / 效果
        price = 0
        effect = ""
        desc = ""
        if len(rows) >= 3:
            tds = rows[2].find_all("td")
            if len(tds) >= 1:
                mm = re.search(r"\d+", " ".join(tds[0].get_text(" ").split()))
                if mm:
                    price = int(mm.group(0))
            if len(tds) >= 2:
                # 效果单元格：第一个 <br> 前是效果，之后是描述
                cell = tds[1]
                parts = []
                for el in cell.descendants:
                    if getattr(el, "name", None) == "br":
                        parts.append("\x00")
                    elif isinstance(el, str):
                        parts.append(str(el))
                raw = "".join(parts)
                chunks = [" ".join(x.split()) for x in raw.split("\x00") if x.strip()]
                if chunks:
                    effect = chunks[0]
                    desc = " ".join(chunks[1:])
        # 兜底：不同配件表格结构不一致，扫描所有行的「效果」th
        if not effect:
            for i, tr in enumerate(rows):
                cells = tr.find_all(["th", "td"])
                for idx, c in enumerate(cells):
                    if c.name != "th" or "效果" not in " ".join(c.get_text(" ").split()):
                        continue
                    val = ""
                    if idx + 1 < len(cells) and cells[idx + 1].name == "td":
                        val = " ".join(cells[idx + 1].get_text(" ").split())
                    if not val and i + 1 < len(rows):
                        nxt = rows[i + 1].find_all(["th", "td"])
                        if nxt and nxt[0].name == "td":
                            val = " ".join(nxt[0].get_text(" ").split())
                    if val:
                        parts2 = [x.strip() for x in val.split("\x00") if x.strip()]
                        effect = parts2[0] if parts2 else val
                        if len(parts2) > 1 and not desc:
                            desc = " ".join(parts2[1:])
                        break
                if effect:
                    break

        fields = []
        if obtain:
            fields.append({"k": "获取方式", "v": _colorize(obtain)})
        if effect:
            fields.append({"k": "效果", "v": _colorize(effect)})
        if desc:
            fields.append({"k": "描述", "v": _colorize(desc)})
        items[name] = {"name": name, "cat": cat, "icon": icon, "fields": fields, "price": price}
    return items


async def build_craft(name: str, item: dict) -> bytes:
    ctx = {
        "name": item["name"],
        "cat": item.get("cat") or "零件",
        "icon": item.get("icon") or "",
        "fields": item.get("fields") or [],
        "price": item.get("price") or 0,
        "stone_icon": "https://media.prts.wiki/a/a9/"
                      "%E9%9B%86%E6%88%90%E6%88%98%E7%95%A5_%E9%81%93%E5%85%B7_%E6%BA%90%E7%9F%B3%E9%94%AD.png",
        "generated": time.strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "craft_card.html", ctx)


@sv_ark_craft.on_command(("加工品", "自然物", "概念体", "配件", "零件"))
async def send_craft(bot: Bot, ev: Event):
    raw = (ev.text or "").strip()
    items = await _fetch_items()
    if not items:
        return await bot.send("获取引擎配件数据失败，请稍后再试")
    names = list(items)
    res = await match(ev, raw, "craft", names, "选择配件",
                      {n: items[n]["icon"] for n in names if items[n].get("icon")})
    if res is None:
        return
    if isinstance(res, (bytes, bytearray)):
        return await send_choices(bot, res, raw)
    await announce(bot, raw, res)
    item = items.get(res)
    if not item:
        return await bot.send(f"没有找到配件「{res}」")
    await bot.send(await build_craft(res, item))
