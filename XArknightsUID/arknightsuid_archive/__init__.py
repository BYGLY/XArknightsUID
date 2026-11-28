"""ark档案 <干员>：以聊天记录（合并转发）形式发送 PRTS 的「干员档案」文本。

档案包含剧情信息，直接发文字容易剧透，所以打包成合并转发，点开才看。
"""
import html as html_lib
import re
from urllib.parse import quote

import httpx

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.segment import Message, MessageSegment
from gsuid_core.sv import SV

sv_archive = SV("ark档案", priority=3)

API = "https://m.prts.wiki/api.php"
BASE = "https://m.prts.wiki/w/"
CHUNK = 600  # 单条转发消息的最大字数

# 档案按这些小节标题切分，每节一条转发消息
SECTION_HEADS = (
    "基础档案", "综合体检测试", "客观履历", "临床诊断分析",
    "档案资料一", "档案资料二", "档案资料三", "档案资料四", "晋升记录",
)

# 「初始开放」「提升信赖至xx%以查看」这类注释统一加方括号
_NOTE = re.compile(
    r"^(初始开放|提升信赖至[^\n]{0,20}以查看|提升至精英阶段[0-9一二]以查看|"
    r"提升至精英化阶段[0-9一二]以查看|信赖[^\n]{0,10}解锁)$"
)

_TAG = re.compile(r"<[^>]+>")


def _to_text(raw_html: str) -> str:
    text = re.sub(r"<(script|style).*?</\1>", "", raw_html, flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(p|div|li|tr|h\d)>", "\n", text, flags=re.I)
    text = _TAG.sub("", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    # 去掉分区标题、"编辑"链接和分隔线
    lines = [re.sub(r"^[—\-－\s]+", "", ln).strip() for ln in text.split("\n")]
    lines = [ln for ln in lines if ln and ln not in ("编辑", "干员档案") and not set(ln) <= {"—", "-", "－"}]
    return "\n".join(lines).strip()


async def fetch_archive(name: str) -> tuple[str, str]:
    """返回 (分区标题, 正文)"""
    async with httpx.AsyncClient(timeout=40, follow_redirects=True) as c:
        r = await c.get(API, params={
            "action": "parse", "page": name, "prop": "sections",
            "format": "json", "formatversion": "2",
        })
        data = r.json()
        sections = (data.get("parse") or {}).get("sections") or []
        target = next((s for s in sections if (s.get("line") or "") == "干员档案"), None)
        if target is None:
            return "", ""

        r2 = await c.get(API, params={
            "action": "parse", "page": name, "prop": "text",
            "section": str(target.get("index")), "format": "json", "formatversion": "2",
        })
        html = ((r2.json().get("parse") or {}).get("text")) or ""
    return target.get("line") or "干员档案", _to_text(html)


def _mark_notes(text: str) -> str:
    out = []
    for ln in text.split("\n"):
        t = ln.strip()
        out.append(f"[{t}]" if _NOTE.match(t) else ln)
    return "\n".join(out)


def _split_by_section(text: str) -> list[str]:
    """按档案小节标题切块；找不到标题就整段返回"""
    blocks: list[str] = []
    cur: list[str] = []
    for ln in text.split("\n"):
        if ln.strip() in SECTION_HEADS and cur:
            blocks.append("\n".join(cur).strip())
            cur = []
        cur.append(ln)
    if cur:
        blocks.append("\n".join(cur).strip())
    return [b for b in blocks if b]


def _chunks(text: str, size: int = CHUNK) -> list[str]:
    """按段落切块，尽量不把一句话拆开"""
    parts, buf = [], ""
    for line in text.split("\n"):
        if len(buf) + len(line) + 1 > size and buf:
            parts.append(buf.rstrip())
            buf = ""
        buf += line + "\n"
    if buf.strip():
        parts.append(buf.rstrip())
    return parts


@sv_archive.on_prefix("档案")
async def send_archive(bot: Bot, ev: Event):
    name = (ev.text or "").strip()
    if not name:
        return await bot.send("用法：ark档案 <干员名>\n例：ark档案 能天使")

    await bot.logger.info(f"[XArknightsUID·档案] 获取 {name}")
    try:
        title, text = await fetch_archive(name)
    except Exception as e:
        logger.error(f"[XArknightsUID·档案] 获取失败: {e}")
        return await bot.send(f"获取失败：{e}")

    if not text:
        return await bot.send(f"没有找到「{name}」的干员档案")

    text = _mark_notes(text)
    nodes = [f"【{name} · {title}】\n来源：{BASE + quote(name)}\n（含剧透，请谨慎展开）"]
    for block in _split_by_section(text):
        nodes.extend(_chunks(block))
    # SnowLuma 用节点昵称拼「XXX的聊天记录」，所以给每个节点指定 name
    title_name = f"【{name} · 干员档案】"
    try:
        raw_nodes = [
            {
                "type": "node",
                "data": {
                    "name": title_name,
                    "uin": str(getattr(bot, "self_id", "") or "0"),
                    "content": [{"type": "text", "data": {"text": chunk}}],
                },
            }
            for chunk in nodes
        ]
        await bot.send(Message(type="node", data=raw_nodes))
    except Exception as e:
        logger.warning(f"[XArknightsUID·档案] 自定义节点失败，退回默认转发: {e}")
        try:
            await bot.send(MessageSegment.node(nodes))
            return None
        except Exception as e2:
            logger.warning(f"[XArknightsUID·档案] 合并转发失败，改为分条发送: {e2}")
        for n in nodes:
            await bot.send(n)
    return None
