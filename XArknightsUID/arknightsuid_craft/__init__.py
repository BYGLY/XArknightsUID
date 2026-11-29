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
        # 角标（tooltip）逐个收集，作为「获取方式」方框
        obtain_parts: list[str] = []
        for tip in ths[1].select("span[data-trigger]"):
            t = " ".join(tip.get_text(" ").split())
            if t and t not in obtain_parts:
                obtain_parts.append(t)
        if obtain and obtain not in obtain_parts and len(obtain_parts) == 0:
            obtain_parts.append(obtain)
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
        # 通用字段扫描：售价 / 效果 / 描述 / 备注
        price = 0
        effect = ""
        desc = ""
        notes: list[str] = []

        def cell_split(td) -> tuple[str, str]:
            b = td.find("b")
            i = td.find("i")
            eff = " ".join((b or td).get_text(" ").split()) if b else ""
            de = " ".join(i.get_text(" ").split()) if i else ""
            if not eff:
                # 无 <b>：取 <br> 之前部分
                raw = "".join(str(x) for x in td.children)
                parts = raw.split("<br")
                eff = " ".join(BeautifulSoup(parts[0], "lxml").get_text(" ").split())
                if len(parts) > 1 and not de:
                    de = " ".join(BeautifulSoup("<br".join(parts[1:]), "lxml").get_text(" ").split())
            return eff, de

        for i, tr in enumerate(rows):
            cells = tr.find_all(["th", "td"])
            for idx, c in enumerate(cells):
                if c.name != "th":
                    continue
                label = " ".join(c.get_text(" ").split())
                if label in ("售价", "价格"):
                    val = ""
                    if idx + 1 < len(cells) and cells[idx + 1].name == "td":
                        val = " ".join(cells[idx + 1].get_text(" ").split())
                    mm = re.search(r"\d+", val)
                    if mm:
                        price = int(mm.group(0))
                elif label == "效果":
                    td = None
                    if idx + 1 < len(cells) and cells[idx + 1].name == "td":
                        td = cells[idx + 1]
                    elif i + 1 < len(rows):
                        nxt = rows[i + 1].find_all(["th", "td"])
                        if nxt:
                            first = nxt[0]
                            ftxt = " ".join(first.get_text(" ").split())
                            if first.name == "td" and re.fullmatch(r"\d+", ftxt):
                                if not price:
                                    price = int(ftxt)
                                if len(nxt) > 1 and nxt[1].name == "td":
                                    td = nxt[1]
                            elif first.name == "td":
                                td = first
                    if td is not None and re.fullmatch(r"\d+", " ".join(td.get_text(" ").split())):
                        mm = re.search(r"\d+", td.get_text(" "))
                        if mm and not price:
                            price = int(mm.group(0))
                        td = None
                    if td is not None:
                        eff, de = cell_split(td)
                        effect = effect or eff
                        desc = desc or de
                elif label in ("备注", "描述"):
                    val = ""
                    if idx + 1 < len(cells) and cells[idx + 1].name == "td":
                        val = " ".join(cells[idx + 1].get_text(" ").split())
                    if not val and i + 1 < len(rows):
                        nxt = rows[i + 1].find_all(["th", "td"])
                        if nxt and nxt[0].name == "td":
                            val = " ".join(nxt[0].get_text(" ").split())
                    if val:
                        if label == "描述":
                            desc = desc or val
                        else:
                            notes.append(val)

        prices: list[dict] = []
        for td in node.find_all("td"):
            for tip in td.select("span.mc-tooltips"):
                label = ""
                for t in tip.select("span[data-trigger]"):
                    lt = " ".join(t.get_text(" ").split())
                    if lt in ("购入所需价格", "基础估价", "售价", "估价", "价格"):
                        label = lt
                        break
                if not label:
                    continue
                # 可见文本 = 整个 tip 去掉 tooltip 文案，再取数字（0 也要保留）
                whole = " ".join(tip.get_text(" ").split())
                tip_txt = ""
                for t in tip.select("span[data-trigger]"):
                    tip_txt = " ".join(t.get_text(" ").split())
                visible = whole.replace(tip_txt, "") if tip_txt else whole
                num = "".join(ch for ch in visible if ch.isdigit())
                # 购入价为 0 时页面不显示数字（只有标签），按 0 处理
                if not num and "估价" not in label:
                    num = "0"
                if num and not any(x["k"] == label for x in prices):
                    prices.append({"k": label, "v": int(num)})
        if not prices and price:
            prices.append({"k": "售价", "v": price})

        if not price:
            for tr in rows[1:5]:
                for td in tr.find_all("td"):
                    txt = " ".join(td.get_text(" ").split())
                    if re.fullmatch(r"\d+", txt):
                        price = int(txt)
                        break
                if price:
                    break

        fields = []
        obtain_html = ""
        if obtain:
            import html as _html

            chips = " ".join(
                f'<span class="chip">{_html.escape(x)}</span>'
                for x in dict.fromkeys(obtain_parts)
            )
            obtain_html = chips

        if desc:
            fields.append({"k": "描述", "v": _colorize(desc)})
        if notes:
            fields.append({"k": "备注", "v": _colorize("\n".join(dict.fromkeys(notes)))})

        # 描述与备注从字段里拆出，模板单独排版
        desc_html = ""
        notes_html = ""
        rest: list[dict] = []
        for fl in fields:
            if fl["k"] == "描述" and not desc_html:
                desc_html = fl["v"]
            elif fl["k"] == "备注" and not notes_html:
                notes_html = fl["v"]
            else:
                rest.append(fl)
        fields = rest

        items[name] = {"name": name, "cat": cat, "icon": icon, "fields": fields,
                       "desc_html": desc_html, "notes_html": notes_html,
                       "effect": effect, "desc2": "", "price": price, "prices": prices,
                       "obtain_html": obtain_html}
    return items


async def build_craft(name: str, item: dict) -> bytes:
    ctx = {
        "name": item["name"],
        "cat": item.get("cat") or "零件",
        "icon": item.get("icon") or "",
        "fields": item.get("fields") or [],
        "price": item.get("price") or 0,
        "prices": item.get("prices") or [],
        "effect": _colorize(item.get("effect") or ""),
        "obtain_html": item.get("obtain_html") or "",
        "desc_html": item.get("desc_html") or "",
        "notes_html": item.get("notes_html") or "",
        "stone_icon": "https://media.prts.wiki/a/a9/"
                      "%E9%9B%86%E6%88%90%E6%88%98%E7%95%A5_%E9%81%93%E5%85%B7_%E6%BA%90%E7%9F%B3%E9%94%AD.png",
        "generated": time.strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "craft_card.html", ctx)


async def _send_selected(bot: Bot, ev: Event):
    """给 arknightsuid_pick 调用的选择回调：ev.text 已是配件名"""
    name = (ev.text or "").strip()
    if not name:
        return
    items = await _fetch_items()
    item = items.get(name)
    if not item:
        return await bot.send(f"没有找到配件「{name}」")
    await bot.send(await build_craft(name, item))


@sv_ark_craft.on_command(("加工品", "自然物", "概念体", "配件", "零件"))
async def send_craft(bot: Bot, ev: Event):
    raw = (ev.text or "").strip()
    items = await _fetch_items()
    if not items:
        return await bot.send("获取引擎配件数据失败，请稍后再试")
    names = list(items)
    res = await match(ev, raw, "craft", names, "选择配件",
                      {n: items[n]["icon"] for n in names if items[n].get("icon")},
                      None, {n: items[n].get("cat") or "配件" for n in names})
    if res is None:
        return
    if isinstance(res, (bytes, bytearray)):
        return await send_choices(bot, res, raw)
    await announce(bot, raw, res)
    item = items.get(res)
    if not item:
        return await bot.send(f"没有找到配件「{res}」")
    await bot.send(await build_craft(res, item))
