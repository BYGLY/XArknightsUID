"""XArknightsUID HTML 渲染工具

基于本地 Playwright 的模板渲染：Jinja2 出 HTML → Chromium 截图 → JPEG 字节。

设计取舍（这台服务器只有 5.6G 物理内存）：
- 渲染串行化（同一时刻只跑一个），避免多个 Chromium 页面同时占用内存；
- 渲染完默认立刻关浏览器（``XARK_KEEP_BROWSER=1`` 可常驻），下次渲染重建约 1~2s；
- 浏览器实例登记在 ``sys.modules`` 里，插件热重载后先关旧实例，防止 Chromium 堆积。

可用环境变量：
- ``XARK_CHROMIUM_EXECUTABLE``：指定 Chromium 可执行文件（默认用 Playwright 自带版本）；
- ``XARK_KEEP_BROWSER``：设为 1 时浏览器常驻不自动关闭（省 1~2s，但长期占内存）。
"""
import atexit
import os
import sys
import time
from pathlib import Path
from typing import Optional, Union

from jinja2 import Environment, FileSystemLoader

from gsuid_core.logger import logger

# ---------- 配置 ----------
EXECUTABLE_ENV = "XARK_CHROMIUM_EXECUTABLE"
KEEP_BROWSER_ENV = "XARK_KEEP_BROWSER"
# 默认常驻浏览器：首次启动后复用，重载插件也不重启；设 XARK_KEEP_BROWSER=0 可恢复用完即关
AUTO_CLOSE_BROWSER = os.getenv(KEEP_BROWSER_ENV, "1").strip() in ("0", "false", "off", "no")

_MAX_BROWSER_USES = 1000
_BROWSER_IDLE_TTL = 120

# 渲染串行锁：保证同一时刻只有一个页面在跑，也让"关浏览器"不会打断别的渲染
_render_lock: Optional[object] = None
_browser_lock: Optional[object] = None
_templates: dict[str, Environment] = {}

_playwright = None
_browser = None
_page = None
_page_uses = 0
_last_used = 0.0

_REGISTRY_KEY = "XArknightsUID.render_utils"
_browser_registry = sys.modules.get("__xark_browser_registry__")
if _browser_registry is None:
    _browser_registry = {}
    sys.modules["__xark_browser_registry__"] = _browser_registry


def _get_lock(name: str):
    """惰性创建 asyncio 锁（模块导入时可能还没有事件循环）"""
    import asyncio

    global _render_lock, _browser_lock
    if _render_lock is None:
        _render_lock = asyncio.Lock()
    if _browser_lock is None:
        _browser_lock = asyncio.Lock()
    return _render_lock if name == "render" else _browser_lock


def _executable_path() -> Optional[str]:
    """读取自定义 Chromium 路径（存在才返回）"""
    path = os.getenv(EXECUTABLE_ENV, "").strip()
    if not path:
        return None
    if not Path(path).exists():
        logger.warning(f"[XArknightsUID·渲染] {EXECUTABLE_ENV}={path} 不存在，改用 Playwright 自带浏览器")
        return None
    return path


def _playwright_available() -> bool:
    try:
        import playwright  # noqa: F401
    except ImportError:
        logger.warning("[XArknightsUID·渲染] 未安装 playwright，HTML 渲染不可用")
        return False
    return True


async def _start_playwright():
    """惰性启动 playwright 驱动（全局只启动一次）"""
    global _playwright
    if _playwright is not None:
        return _playwright
    from playwright.async_api import async_playwright

    _playwright = await async_playwright().start()
    return _playwright


async def _close_browser():
    """关闭当前浏览器与页面（幂等）"""
    global _browser, _page, _page_uses
    page, browser = _page, _browser
    _page, _browser, _page_uses = None, None, 0
    if page is not None:
        try:
            if not page.is_closed():
                await page.close()
        except Exception:
            pass
    if browser is not None:
        try:
            if browser.is_connected():
                await asyncio_wait_for(browser.close(), 5.0)
        except Exception:
            pass
    try:
        _browser_registry.pop(_REGISTRY_KEY, None)
    except Exception:
        pass


async def asyncio_wait_for(coro, timeout: float):
    import asyncio

    return await asyncio.wait_for(coro, timeout)


def _close_browser_sync():
    """进程退出时兜底关闭浏览器（atexit 里没有事件循环）"""
    import asyncio

    browser = _browser_registry.get(_REGISTRY_KEY)
    if browser is None:
        return
    try:
        if browser.is_connected():
            asyncio.run(browser.close())
    except Exception:
        pass
    finally:
        _browser_registry.pop(_REGISTRY_KEY, None)


atexit.register(_close_browser_sync)


async def _ensure_browser():
    """确保浏览器可用；返回 browser 或 None"""
    global _browser, _page_uses, _last_used, _playwright

    if not _playwright_available():
        return None

    async with _get_lock("browser"):
        now = time.monotonic()

        # 热重载后优先复用旧 Chromium：插件重载时不再关闭浏览器，省掉 1~2s 冷启动
        if _browser is None:
            pw_old = _browser_registry.get("_pw")
            if pw_old is not None:
                _playwright = pw_old      # 保住 playwright 驱动，避免其被 GC 后断开浏览器
            old = _browser_registry.get(_REGISTRY_KEY)
            if old is not None:
                try:
                    if old.is_connected():
                        _browser = old
                        _last_used = now
                        logger.info("[XArknightsUID·渲染] 复用热重载前的 Chromium 实例")
                        return _browser
                except Exception:
                    pass

        if _browser is not None and not _browser.is_connected():
            await _close_browser()

        expired = (
            _browser is None
            or _page_uses >= _MAX_BROWSER_USES
            or (_last_used > 0 and now - _last_used > _BROWSER_IDLE_TTL)
        )
        if expired:
            if _browser is not None:
                await _close_browser()

            pw = await _start_playwright()
            if pw is not None:
                _browser_registry["_pw"] = pw

            # 走到这里说明旧实例不可用（未连接），清理掉注册痕迹即可
            _browser_registry.pop(_REGISTRY_KEY, None)

            launch_kwargs = {
                "args": [
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-gpu",
                    "--no-zygote",
                    "--renderer-process-limit=1",
                    "--disable-dev-shm-usage",
                ]
            }
            exe = _executable_path()
            if exe:
                launch_kwargs["executable_path"] = exe

            try:
                _browser = await pw.chromium.launch(**launch_kwargs)
            except Exception as e:
                logger.error(
                    f"[XArknightsUID·渲染] 启动 Chromium 失败: {e}\n"
                    f"  提示: 在 gsuid_core 目录执行 `uv run playwright install chromium`，"
                    f"或设置环境变量 {EXECUTABLE_ENV} 指向可用的 chromium 可执行文件"
                )
                _browser = None
                return None

            _browser_registry[_REGISTRY_KEY] = _browser
            _page_uses = 0
            logger.info("[XArknightsUID·渲染] Chromium 已启动")

        _last_used = now
        return _browser


async def _ensure_page(browser):
    """取一个可复用的页面"""
    global _page
    if _page is not None and not _page.is_closed():
        return _page
    _page = await browser.new_page(viewport={"width": 1200, "height": 1000})
    return _page


def get_templates(template_dir: Union[str, Path]) -> Environment:
    """获取（或创建）模板目录对应的 Jinja2 环境"""
    key = str(template_dir)
    if key not in _templates:
        _templates[key] = Environment(loader=FileSystemLoader(str(template_dir)))
    return _templates[key]


async def render_html(
    template_dir: Union[str, Path],
    template_name: str,
    context: dict,
) -> Optional[bytes]:
    """渲染 HTML 模板为 JPEG 字节；失败返回 None（调用方负责兜底提示）"""
    try:
        template = get_templates(template_dir).get_template(template_name)
        html_content = template.render(**context)
    except Exception as e:
        logger.error(f"[XArknightsUID·渲染] 模板渲染失败: {e}")
        return None

    start = time.time()
    async with _get_lock("render"):
        try:
            browser = await _ensure_browser()
            if browser is None:
                return None

            page = await _ensure_page(browser)
            await page.set_content(html_content, wait_until="load")
            await page.wait_for_selector(".container", timeout=8000)

            size = await page.locator(".container").evaluate(
                """(el) => {
                    const rect = el.getBoundingClientRect();
                    return {
                        width: Math.ceil(Math.max(rect.width, el.scrollWidth)),
                        height: Math.ceil(Math.max(rect.height, el.scrollHeight)),
                    };
                }"""
            )
            if size and size.get("width") and size.get("height"):
                await page.set_viewport_size(
                    {
                        "width": max(1, int(size["width"])),
                        "height": max(1, int(size["height"])),
                    }
                )

            screenshot = await page.locator(".container").screenshot(type="jpeg", quality=90)
            logger.info(
                f"[XArknightsUID·渲染] 渲染成功，耗时 {time.time() - start:.2f}s，"
                f"HTML {len(html_content) / 1024:.0f}KB，图片 {len(screenshot)}B"
            )
            return screenshot
        except Exception as e:
            logger.error(f"[XArknightsUID·渲染] Playwright 执行失败: {e}")
            # 页面可能已损坏，丢弃以便下次重建
            global _page
            _page = None
            return None
        finally:
            if AUTO_CLOSE_BROWSER:
                await _close_browser()


def image_to_base64(image_path: Union[str, Path], quality: int = 0) -> str:
    """图片文件转 base64 data URL（quality=0 原格式；>0 转 WebP 有损）"""
    import base64

    path = Path(image_path)
    if not path.exists():
        return ""
    try:
        if quality > 0:
            from io import BytesIO

            from PIL import Image

            with Image.open(path) as img:
                buf = BytesIO()
                img.convert("RGBA").save(buf, format="WEBP", quality=quality)
            return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode("utf-8")

        ext = path.suffix.lstrip(".").lower()
        if ext == "jpg":
            ext = "jpeg"
        return f"data:image/{ext};base64," + base64.b64encode(path.read_bytes()).decode("utf-8")
    except Exception as e:
        logger.warning(f"[XArknightsUID·渲染] 图片转 base64 失败: {path}, {e}")
        return ""
