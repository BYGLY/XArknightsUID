"""反推模式通用渲染：传入已构造好的上下文与图标，输出图片。"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..arknightsuid_card.render_utils import render_html

TEMPLATE_DIR = Path(__file__).parent / "templates"
TZ_CST = timezone(timedelta(hours=8))


async def render_reverse(ctx: dict) -> bytes | None:
    ctx = dict(ctx)
    ctx.setdefault("generated", datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M"))
    ctx.setdefault("mats", [])
    return await render_html(TEMPLATE_DIR, "reverse_card.html", ctx)
