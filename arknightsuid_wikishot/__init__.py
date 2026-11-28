"""ark图鉴 <干员>：把 PRTS 干员页按分区截图发送。

分区列表来自 MediaWiki API（action=parse&prop=sections），再用 Playwright
按每个分区锚点的纵坐标裁切截图，保证「干员信息 / 特性 / 获取方式」等分区各自独立。
"""
import httpx
from urllib.parse import quote

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.segment import MessageSegment
from gsuid_core.sv import SV

from ..utils.fuzzy import announce, match, send_choices

sv_wikishot = SV("ark图鉴", priority=3)

BASE = "https://m.prts.wiki/w/"
API = "https://m.prts.wiki/api.php"
MAX_SECTIONS = 40
# 这些一级分区不截图（档案/语音/模型/注释，以及末尾的页面页脚）
SKIP_SECTIONS = {"干员档案", "语音记录", "注释与链接", "干员模型", "注释", "外部链接"}

_JS_SKILLS = """
(sectionId) => {
  const h = document.getElementById(sectionId);
  if (!h) return null;
  const root = h.closest('.mw-heading') || h;
  let el = root.nextElementSibling;
  const ys = [];
  let end = null;
  let guard = 0;
  while (el && el.tagName !== 'H2' && !(el.classList && el.classList.contains('mw-heading')) && guard++ < 60) {
    // 每个技能的标题是 <p>技能N（精英X开放）</p>，用它当切分点
    for (const p of el.querySelectorAll('p')) {
      if (/^技能 *[0-9１-９]/.test((p.innerText || '').trim())) {
        ys.push(Math.round(p.getBoundingClientRect().top + window.scrollY));
      }
    }
    for (const t of el.querySelectorAll('table')) {
      end = Math.round(t.getBoundingClientRect().bottom + window.scrollY);
    }
    end = Math.round(el.getBoundingClientRect().bottom + window.scrollY);
    el = el.nextElementSibling;
  }
  const uniq = [...new Set(ys)].sort((a, b) => a - b);
  return { starts: uniq, end: end };
}
"""

_JS_Y = """
(ids) => {
  return ids.map(id => {
    const el = document.getElementById(id);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { id, y: Math.round(r.top + window.scrollY) };
  }).filter(Boolean).sort((a, b) => a.y - b.y)
    .map((x, i, arr) => ({ id: x.id, y: x.y, next: i + 1 < arr.length ? arr[i + 1].y : null }));
}
"""


async def fetch_sections(name: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
        r = await c.get(API, params={
            "action": "parse", "page": name, "prop": "sections",
            "format": "json", "formatversion": "2",
        })
        r.raise_for_status()
        data = r.json()
    if "error" in data:
        return []
    return (data.get("parse") or {}).get("sections") or []



def _char_names() -> list[str]:
    import json

    from gsuid_core.data_store import get_res_path

    try:
        p = get_res_path() / "ArknightsUID" / "resource" / "gamedata" / "character_table.json"
        tab = json.loads(p.read_text(encoding="utf-8"))
        return [v["name"] for v in tab.values() if v.get("name") and v.get("profession") not in ("TOKEN", "TRAP", None)]
    except Exception:
        return []


async def capture_sections(name: str, limit: int = MAX_SECTIONS, only: str = "") -> list[tuple[str, bytes]]:
    from playwright.async_api import async_playwright

    sections = await fetch_sections(name)
    # 只按「一级分区」切图：模组 / 特勤培训这类分区连同其子条目整块截一张
    # 用全部一级分区算分界（被跳过的分区也要当边界），避免最后一个分区把下一区带进来
    sections = [x for x in sections if str(x.get("toclevel")) == "1"]
    keep_anchors = {
        x.get("anchor") for x in sections
        if (x.get("line") or "").strip() not in SKIP_SECTIONS
    }
    if not sections:
        return []

    shots: list[tuple[str, bytes]] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-gpu", "--disable-dev-shm-usage"]
        )
        try:
            page = await browser.new_page(viewport={"width": 1000, "height": 1600})
            await page.goto(BASE + quote(name), wait_until="load", timeout=45000)
            # 懒加载图片先改成 eager，再滚动到底触发加载，最后等所有图片 complete
            await page.evaluate("""() => {
                document.querySelectorAll('img[loading="lazy"]').forEach(i => { i.loading = 'eager'; });
            }""")
            await page.evaluate("""() => new Promise(r => {
                window.scrollTo(0, document.body.scrollHeight);
                setTimeout(() => { window.scrollTo(0, 0); r(); }, 1200);
            })""")
            try:
                await page.wait_for_function(
                    "() => Array.from(document.images).every(i => i.complete)", timeout=20000
                )
            except Exception:
                logger.warning("[XArknightsUID·图鉴] 部分图片未能加载完成，继续截图")
            await page.wait_for_timeout(800)
            ids = [s["anchor"] for s in sections if s.get("anchor")]
            positions = await page.evaluate(_JS_Y, ids)
            pos_map = {p["id"]: p for p in positions}
            total_h = await page.evaluate("() => document.body.scrollHeight")
            # 正文容器的底部：最后一个分区截到这里为止，避免把页面页脚也带进去
            content_bottom = await page.evaluate("""() => {
                const sel = ['.mw-parser-output', '#mw-content-text', '.mw-body-content'];
                let bottom = 0;
                sel.forEach(s => document.querySelectorAll(s).forEach(el => {
                    const r = el.getBoundingClientRect();
                    bottom = Math.max(bottom, Math.round(r.bottom + window.scrollY));
                }));
                return bottom || document.body.scrollHeight;
            }""")

            title_by_anchor = {x.get("anchor"): (x.get("line") or "内容") for x in sections}
            targets = [p for p in positions if p["id"] in keep_anchors]
            if only:
                # 先精确匹配分区名；命中就只截这一个，避免「技能」把
                # 后勤技能 / 技能升级材料 一起带出来
                exact = [p for p in targets if (title_by_anchor.get(p["id"]) or "") == only]
                targets = exact or [
                    p for p in targets if only in (title_by_anchor.get(p["id"]) or "")
                ]
                if not targets:
                    raise ValueError("__NO_SECTION__")
            for pos in targets[:limit]:
                title = title_by_anchor.get(pos["id"]) or "内容"
                # 起点略向上含标题，终点卡在下一个分区标题之前 6px，避免截到下一区
                top = max(0, pos["y"] - 6)
                if pos["next"]:
                    bottom = pos["next"] - 6
                else:
                    # 最后一个分区：截到正文底部，但至少留 300px，避免误判导致大截断
                    bottom = max(content_bottom, top + 300)
                    bottom = min(bottom, total_h, top + 4000)
                height = max(160, min(bottom - top, 4000))
                if title == "技能":
                    info = await page.evaluate(_JS_SKILLS, pos["id"]) or {}
                    starts = [y for y in (info.get("starts") or []) if y]
                    sec_end = info.get("end") or (top + height)
                    if not starts:
                        # 该干员没有技能（如 1 星），整段跳过，避免多截
                        continue
                    if len(starts) >= 1:
                        # 技能数量以页面实际出现为准（2 技能的干员不再切 3 张）
                        bounds = starts + [sec_end]
                        for i in range(len(starts)):
                            y0 = max(0, bounds[i] - 6)
                            y1 = bounds[i + 1] - 4
                            h_i = max(120, y1 - y0)
                            img = await page.screenshot(
                                clip={"x": 0, "y": y0, "width": 1000, "height": h_i},
                                full_page=True, type="jpeg", quality=92,
                            )
                            shots.append((f"技能{i + 1}", img))
                        continue
                    part = height
                    for i in range(0):
                        img = await page.screenshot(
                            clip={"x": 0, "y": top + i * part, "width": 1000, "height": max(120, part - 40)},
                            full_page=True, type="jpeg", quality=92,
                        )
                        shots.append((f"技能{i + 1}", img))
                    continue
                img = await page.screenshot(
                    clip={"x": 0, "y": top, "width": 1000, "height": height},
                    full_page=True, type="jpeg", quality=92,
                )
                shots.append((title, img))
        finally:
            await browser.close()
    return shots


@sv_wikishot.on_prefix("图鉴")
async def send_wiki_shots(bot: Bot, ev: Event):
    raw = (ev.text or "").strip()
    if not raw:
        return await bot.send("用法：ark图鉴 <干员名> [分区]\n例：ark图鉴 能天使\n     ark图鉴 能天使 特性")

    parts = raw.split()
    name = parts[0]
    only = " ".join(parts[1:]) if len(parts) > 1 else ""
    raw_name = name
    _res = await match(ev, name, "wikishot", _char_names(), "选择干员")
    if _res is None:
        return
    if isinstance(_res, (bytes, bytearray)):
        return await send_choices(bot, _res, name)
    name = _res

    await announce(bot, raw_name, name)
    await bot.logger.info(f"[XArknightsUID·图鉴] 获取 {name} 分区={only or '全部'}")
    url = BASE + quote(name)
    await bot.send(f"正在获取「{name}」的图鉴，请稍候…")
    try:
        shots = await capture_sections(name, only=only)
    except ValueError as e:
        if str(e) == "__NO_SECTION__":
            secs = await fetch_sections(name)
            names = "、".join(x.get("line") or "" for x in secs if x.get("anchor"))
            return await bot.send(f"没有找到分区「{only}」\n可选分区：{names}")
        raise
    except Exception as e:
        logger.error(f"[XArknightsUID·图鉴] 截图失败: {e}")
        return await bot.send(f"截图失败：{e}\n请确认干员名与 PRTS 一致")

    if not shots:
        return await bot.send(f"没有找到「{name}」的图鉴内容")

    # 拿到内容后再单独发一条原站链接
    await bot.send(f"来源：{url}")

    # 未指定分区：全部截图合并成一条聊天记录，避免刷屏
    if not only:
        nodes = [f"【{name} · 图鉴】\n来源：{url}"] + [img for _, img in shots]
        try:
            await bot.send(MessageSegment.node(nodes))
            await bot.logger.info(f"[XArknightsUID·图鉴] 已合并发送 {len(shots)} 张")
            return None
        except Exception as e:
            logger.warning(f"[XArknightsUID·图鉴] 合并转发失败，改为逐张发送: {e}")

    for title, img in shots:
        try:
            await bot.send(img)
            await bot.logger.info(f"[XArknightsUID·图鉴] 已发送「{title}」({len(img)}B)")
        except Exception as e:
            logger.warning(f"[XArknightsUID·图鉴] 「{title}」发送失败: {e}")
    return None
