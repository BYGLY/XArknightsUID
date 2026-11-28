"""公告渲染：把鹰角公告 HTML 直接套进自研模板，用 Playwright 出图。"""
import ssl
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
from bs4 import BeautifulSoup
from gsuid_core.logger import logger

from ..arknightsuid_card.render_utils import render_html
from .model import BulletinData

TEMPLATE_DIR = Path(__file__).parent / "templates"
TZ_CST = timezone(timedelta(hours=8))
CTX = ssl._create_unverified_context()

_DROP = re.compile(r"<(script|style|iframe)[^>]*>.*?</\1>", re.S | re.I)


def _clean(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.find_all(["script", "style", "iframe", "video"]):
        tag.decompose()
    for img in soup.find_all("img"):
        src = img.get("src") or ""
        if src.startswith("//"):
            img["src"] = "https:" + src
        elif src.startswith("/"):
            img["src"] = "https://ak.hycdn.cn" + src
        img.attrs.pop("width", None)
        img.attrs.pop("height", None)
    body = soup.body
    inner = body.decode_contents() if body else soup.decode_contents()
    return _DROP.sub("", inner)


async def _download(url: str) -> bytes | None:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, ssl=CTX, timeout=aiohttp.ClientTimeout(total=25)) as r:
                if r.status != 200:
                    return None
                return await r.read()
    except Exception as e:
        logger.warning(f"[XArknightsUID·公告] 下载图片失败: {e}")
        return None


async def get_ann_img(data: BulletinData) -> str | bytes:
    if data.displayType == 2:
        raw = await _download(data.bannerImageUrl)
        return raw if raw else "公告图片下载失败"

    if data.displayType != 1:
        return "暂不支持的公告类型"

    content = _clean(data.content or "")
    ctx = {
        "title": (data.title or "").replace("\\n", ""),
        "banner": data.bannerImageUrl or "",
        "time": data.displayTime or "",
        "content": content,
        "generated": datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M"),
    }
    img = await render_html(TEMPLATE_DIR, "ann_card.html", ctx)
    return img if img else "公告渲染失败"
