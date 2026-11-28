"""永久磁盘图片缓存（XArknightsUID）

- 不变化的资源（干员头像 / 蚀刻章 / 精英·职业·潜能图标 / 游戏数据图片等）
  首次从网络下载后永久落盘，之后直接读本地文件，不再请求网络。
- 进程内 dict 加速（同一进程只读一次磁盘）。
- 缓存目录：/home/admin/gsuid_core/data/XArknightsUID/cache/（不随插件更新丢失）
"""
import asyncio
import base64
import hashlib
import time
from pathlib import Path

import aiohttp
from gsuid_core.logger import logger

CACHE_DIR = Path("/home/admin/gsuid_core/data/XArknightsUID/cache")

_TIMEOUT = aiohttp.ClientTimeout(total=15)

# url -> data-url（进程内加速；"" 表示下载失败，避免反复请求）
_mem: dict[str, str] = {}


def _detect(data: bytes) -> tuple[str, str]:
    """返回 (扩展名, mime)"""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:4] == b"GIF8":
        return "gif", "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    if data[:2] == b"BM":
        return "bmp", "image/bmp"
    return "bin", "application/octet-stream"


def _cache_path(url: str) -> Path:
    h = hashlib.md5(url.encode("utf-8")).hexdigest()
    return CACHE_DIR / f"{h}.img"


async def _download(session: aiohttp.ClientSession, url: str) -> bytes | None:
    try:
        async with session.get(url, headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
        }, timeout=_TIMEOUT) as r:
            if r.status != 200:
                return None
            return await r.read()
    except Exception as e:
        logger.warning(f"[XArknightsUID·缓存] 下载失败 {url}: {e}")
        return None


async def get_cached_b64(session: aiohttp.ClientSession, url: str) -> str:
    """按 URL 取图片 data URL：进程内存 -> 磁盘 -> 网络下载后写盘（永久缓存）"""
    if not url:
        return ""
    hit = _mem.get(url)
    if hit is not None:
        return hit

    p = _cache_path(url)
    data: bytes | None = None
    if p.exists():
        try:
            data = p.read_bytes()
        except Exception:
            data = None
    if data is None:
        data = await _download(session, url)
        if data:
            try:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.rename(p)
                logger.debug(f"[XArknightsUID·缓存] 已缓存 {url}")
            except Exception as e:
                logger.warning(f"[XArknightsUID·缓存] 写盘失败 {url}: {e}")

    if not data:
        _mem[url] = ""
        return ""

    _ext, mime = _detect(data)
    b64 = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("utf-8"))
    _mem[url] = b64
    return b64


async def get_webp_b64(session: aiohttp.ClientSession, url: str, max_w: int) -> str:
    """磁盘缓存原始图 + 按 max_w 缩放转 WebP（大幅降低 HTML 体积与渲染内存）

    - 原始字节永久缓存磁盘（不随尺寸重复下载）
    - 缩放结果按 url@max_w 内存缓存
    - 失败自动退回原始 data URL
    """
    if not url:
        return ""
    key = f"{url}@{max_w}"
    hit = _mem.get(key)
    if hit is not None:
        return hit

    raw = await get_cached_b64(session, url)
    if not raw:
        _mem[key] = ""
        return ""

    p = _cache_path(url)
    data = None
    if p.exists():
        try:
            data = p.read_bytes()
        except Exception:
            data = None
    if data is None:
        # 磁盘缺失（异常情况）退回原图
        _mem[key] = raw
        return raw

    try:
        import io

        from PIL import Image

        im = Image.open(io.BytesIO(data))
        im.load()
        w, h = im.size
        if w > max_w:
            nh = max(1, round(h * max_w / w))
            im = im.resize((max_w, nh), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=82, method=4)
        b64 = "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode("utf-8")
        _mem[key] = b64
        return b64
    except Exception as e:
        logger.warning(f"[XArknightsUID·缓存] WebP 转换失败 {url}: {e}")
        _mem[key] = raw
        return raw


async def prefetch(session: aiohttp.ClientSession, urls: list[str], limit: int = 8) -> None:
    """预热一批 URL（限并发），通常用于渲染前批量拉取"""
    sem = asyncio.Semaphore(limit)

    async def _one(u: str):
        async with sem:
            await get_cached_b64(session, u)

    await asyncio.gather(*[_one(u) for u in urls if u])
