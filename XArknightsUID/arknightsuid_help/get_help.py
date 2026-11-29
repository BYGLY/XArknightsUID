import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiofiles
from gsuid_core.help.draw_new_plugin_help import get_new_help
from gsuid_core.help.model import PluginHelp
from gsuid_core.logger import logger
from gsuid_core.sv import get_plugin_available_prefix
from PIL import Image, ImageDraw, ImageFont

from ..version import (
    Arknights_Client_version,
    Arknights_Res_version,
    XArknightsUID_version,
)

ICON = Path(__file__).parent.parent.parent / "ICON.png"
TEXT_PATH = Path(__file__).parent / "texture2d"
HELP_DATA = Path(__file__).parent / "Help.json"
ICON_DIR = Path(__file__).parent / "icons"
# 分类顺序对应 icons/1..7.png；8.png 为插件主图标
CATEGORY_ICON_ORDER = ["1.png", "2.png", "3.png", "4.png", "5.png", "7.png", "6.png"]

PREFIX = get_plugin_available_prefix("XArknightsUID")
TZ_CST = timezone(timedelta(hours=8))
FOOTER_TEXT = "Power by GsCore & Created By XArknightsUID"


FONT_PATH = Path(__file__).parent.parent / "utils" / "fonts" / "SourceHanSansCN-Medium.ttf"
BANNER_SIZE = (1545, 300)
BANNER_COLOR = (13, 21, 27, 255)      # 顶部横幅纯色；想换色改这里


PRTS_HOME = "https://m.prts.wiki/w/%E9%A6%96%E9%A1%B5"
_BANNER_CACHE_TTL = 6 * 3600
_BAD_WORDS = ("Mpbutton", "头像", "图标", "稀有度", "Logo", "logo")


def _banner_meta_path() -> Path:
    from gsuid_core.data_store import get_res_path

    d = get_res_path() / "ArknightsUID"
    d.mkdir(parents=True, exist_ok=True)
    return d / "prts_banner.json"


def _banner_cache_path() -> Path:
    from gsuid_core.data_store import get_res_path

    d = get_res_path() / "ArknightsUID"
    d.mkdir(parents=True, exist_ok=True)
    return d / "prts_banner.jpg"


def _build_banner() -> Image.Image:
    """纯色顶部横幅（拉取 PRTS 失败时的兜底）"""
    return Image.new("RGBA", BANNER_SIZE, BANNER_COLOR)


def _apply_scrim(img: Image.Image) -> Image.Image:
    """左侧压暗，保证标题在亮色立绘上也清晰"""
    w, h = img.size
    strip = Image.new("L", (w, 1))
    for x in range(w):
        strip.putpixel((x, 0), int(210 * max(0.0, 1 - x / (w * 0.60)) ** 1.3))
    black = Image.new("RGBA", (w, h), (3, 6, 10, 255))
    black.putalpha(strip.resize((w, h)))
    return Image.alpha_composite(img.convert("RGBA"), black)


def _fit_banner(img: Image.Image) -> Image.Image:
    """等比缩放到 1545 宽后居中裁切到 300 高"""
    w, h = img.size
    scale = BANNER_SIZE[0] / w
    # 只锁宽度，高度完整保留，不裁切
    img = img.resize((BANNER_SIZE[0], max(1, int(h * scale))), Image.LANCZOS)
    return _apply_scrim(img.convert("RGBA"))


async def _fetch_prts_banner() -> Image.Image | None:
    """抓 PRTS 手机版首页最顶上的公告图作为横幅"""
    import re
    import time

    import aiohttp

    cache = _banner_cache_path()
    meta_path = _banner_meta_path()
    cached_url = ""
    try:
        import json as _json

        cached_url = (_json.loads(meta_path.read_text(encoding="utf-8")) or {}).get("url", "")
    except Exception:
        cached_url = ""

    ua = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
          "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148")
    try:
        async with aiohttp.ClientSession(headers={"User-Agent": ua}) as sess:
            async with sess.get(PRTS_HOME, timeout=aiohttp.ClientTimeout(total=20)) as r:
                html = await r.text(errors="ignore")
            urls = re.findall(r"https://media\.prts\.wiki/[^\s\"'<>]+?\.(?:jpg|jpeg|png)", html)
            pick = ""
            for u in urls:
                if any(bad in u for bad in _BAD_WORDS):
                    continue
                pick = u
                break
            if not pick:
                return None
            # 图片没换：直接用已有缓存（缓存永久有效）
            if pick == cached_url and cache.exists():
                try:
                    return Image.open(cache).convert("RGBA")
                except Exception:
                    pass
            async with sess.get(pick, timeout=aiohttp.ClientTimeout(total=25)) as r2:
                if r2.status != 200:
                    return None
                raw = await r2.read()
        import io

        img = Image.open(io.BytesIO(raw)).convert("RGB")
        banner = _fit_banner(img)
        try:
            import json as _json

            banner.convert("RGB").save(cache, quality=92)
            meta_path.write_text(_json.dumps({"url": pick}, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        return banner
    except Exception as e:
        logger.warning(f"[XArknightsUID·帮助] 抓取 PRTS 横幅失败: {e}")
        return None


def _build_footer() -> Image.Image:
    img = Image.new("RGBA", (1200, 56), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(str(FONT_PATH), 24)
    except Exception:
        try:
            font = ImageFont.load_default(size=24)
        except TypeError:
            font = ImageFont.load_default()
    draw.text((600, 28), FOOTER_TEXT, fill=(150, 156, 166, 255), anchor="mm", font=font)
    return img


async def get_help_data() -> dict[str, PluginHelp]:
    async with aiofiles.open(HELP_DATA, "rb") as file:
        data = json.loads(await file.read())

    # 每个分类下所有命令统一使用该分类的图标
    for idx, (_, block) in enumerate(data.items()):
        icon_name = CATEGORY_ICON_ORDER[min(idx, len(CATEGORY_ICON_ORDER) - 1)]
        icon_path = ICON_DIR / icon_name
        for cmd in block.get("data", []):
            cmd["icon"] = str(icon_path)
    return data


async def get_help():
    return await get_new_help(
        plugin_name="XArknightsUID",
        plugin_info={f"v{XArknightsUID_version}": ""},
        plugin_icon=Image.open(ICON_DIR / "8.png"),
        plugin_help=await get_help_data(),
        plugin_prefix=PREFIX,
        help_mode="dark",
        banner_sub_text=datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M:%S"),
        banner_title_color=(255, 255, 255),
        banner_title_stroke=(58, 58, 58),
        banner_title_stroke_width=3,
        help_bg=Image.open(TEXT_PATH / "bg.jpg"),
        banner_bg=(await _fetch_prts_banner()) or _build_banner(),
        footer=_build_footer(),
        enable_cache=False,   # 副标题带实时时间，且横幅每次比对，禁用整体缓存
    )
