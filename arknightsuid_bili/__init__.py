"""B 站「明日方舟」官方账号动态（uid 161775300）

- 与公告订阅共用同一份订阅表（task_name = 订阅明日方舟公告）
- 新动态自动推送到已订阅的群，图片按原图发送
- 命令：ark动态 / arkB站动态（手动看最近 3 条，便于测试）
"""
import asyncio
import hashlib
import json
import random
import ssl
import time
import urllib.parse

import aiohttp

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV
from gsuid_core.subscribe import gs_subscribe

sv_bili = SV("arkB站动态", priority=4)
sv_bili_login = SV("arkB站登录", priority=5, pm=0)      # 仅管理员
sv_bili_logout = SV("arkB站退出登录", priority=5, pm=0)

BILI_UID = "161775300"
TASK_NAME = "订阅明日方舟公告"          # 复用公告订阅
FEED_API = "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space"

# 中奖 / 开奖类动态不推送
_LOTTERY_WORDS = (
    "中奖", "开奖", "获奖", "抽奖结果", "兑奖", "领奖", "奖品发放",
    "恭喜以下", "获奖名单", "中奖名单", "抽奖公示", "开奖结果",
)


def _collect_texts(obj, out=None):
    """递归收集 JSON 里所有像正文的字符串（不同动态类型字段位置不一样）"""
    if out is None:
        out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and k in ("text", "title", "description", "summary", "content", "comment"):
                if len(v.strip()) >= 6:
                    out.append(v.strip())
            else:
                _collect_texts(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_texts(v, out)
    return out


def _is_lottery(text: str) -> bool:
    t = text or ""
    return any(w in t for w in _LOTTERY_WORDS)
NAV_API = "https://api.bilibili.com/x/web-interface/nav"
SPI_API = "https://api.bilibili.com/x/frontend/finger/spi"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
CTX = ssl._create_unverified_context()

_WBI_TAB = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49, 33, 9,
            42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1,
            60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52]

_WBI_CACHE: dict = {"ts": 0.0, "mixin": "", "cookie": ""}


def _cookie_path():
    from gsuid_core.data_store import get_res_path

    d = get_res_path() / "ArknightsUID"
    d.mkdir(parents=True, exist_ok=True)
    return d / "bili_cookie.json"


def load_cookie() -> str:
    try:
        d = json.loads(_cookie_path().read_text(encoding="utf-8"))
        parts = [f"{k}={v}" for k, v in d.items() if v]
        return "; ".join(parts)
    except Exception:
        return ""


def save_cookie(data: dict):
    _cookie_path().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def clear_cookie():
    try:
        _cookie_path().unlink()
    except Exception:
        pass


async def _get(session, url, cookie=""):
    headers = {"User-Agent": UA, "Referer": f"https://space.bilibili.com/{BILI_UID}/dynamic"}
    if cookie:
        headers["Cookie"] = cookie
    async with session.get(url, headers=headers, ssl=CTX, timeout=aiohttp.ClientTimeout(total=15)) as r:
        return await r.json(content_type=None)


async def _wbi(session):
    """获取 wbi mixinKey 与匿名 cookie，缓存 1 小时"""
    if _WBI_CACHE["mixin"] and time.time() - _WBI_CACHE["ts"] < 3600:
        return _WBI_CACHE["mixin"], _WBI_CACHE["cookie"]
    nav = await _get(session, NAV_API)
    img = nav["data"]["wbi_img"]["img_url"].split("/")[-1].split(".")[0]
    sub = nav["data"]["wbi_img"]["sub_url"].split("/")[-1].split(".")[0]
    raw = img + sub
    mixin = "".join(raw[i] for i in _WBI_TAB)
    spi = await _get(session, SPI_API)
    cookie = f'buvid3={spi["data"]["b_3"]}; buvid4={spi["data"]["b_4"]}'
    _WBI_CACHE.update(ts=time.time(), mixin=mixin, cookie=cookie)
    return mixin, cookie


def _sign(mixin: str, params: dict) -> str:
    p = sorted(params.items())
    p.append(("w_rid", hashlib.md5(
        (urllib.parse.urlencode(p) + mixin).encode()).hexdigest()))
    return urllib.parse.urlencode(p)


def _parse_item(item: dict) -> dict | None:
    mod = item.get("modules") or {}
    dyn = mod.get("module_dynamic") or {}
    author = mod.get("module_author") or {}
    major = dyn.get("major") or {}

    text = (dyn.get("desc") or {}).get("text") or ""
    if not text.strip():
        # 不同类型动态正文位置不同，兜底全量扫描
        cand = _collect_texts(mod)
        if cand:
            text = "\n".join(dict.fromkeys(cand))[:400]
    images = []

    opus = major.get("opus") or {}
    if opus.get("pics"):
        images = [p.get("url") for p in opus["pics"] if p.get("url")]
        if not text:
            text = (opus.get("summary") or {}).get("text") or ""
    draw = major.get("draw") or {}
    if not images and draw.get("items"):
        images = [d.get("src") for d in draw["items"] if d.get("src")]
    archive = major.get("archive") or {}
    if archive.get("cover"):
        images = [archive["cover"]]
        if not text:
            text = f"投稿视频：{archive.get('title', '')}"
    article = major.get("article") or {}
    if article.get("covers"):
        images = article["covers"][:4]
        if not text:
            text = f"专栏：{article.get('title', '')}"

    if not text:
        text = "（图片动态）" if images else "（无正文，点链接查看）"

    return {
        "id": item.get("id_str") or "",
        "time": author.get("pub_time") or "",
        "ts": int(author.get("pub_ts") or 0),
        "text": text.strip(),
        "images": [u for u in images if u][:4],
        "url": f"https://t.bilibili.com/{item.get('id_str')}",
    }


async def fetch_latest(limit: int = 10) -> list[dict]:
    async with aiohttp.ClientSession() as session:
        mixin, anon = await _wbi(session)
        cookie = load_cookie() or anon
        params = {"host_mid": BILI_UID, "wts": str(int(time.time()))}
        data = await _get(session, f"{FEED_API}?{_sign(mixin, params)}", cookie)
    if data.get("code") != 0:
        logger.warning(f"[XArknightsUID·B站] 拉取动态失败: {data.get('code')} {data.get('message')}")
        return []
    items = (data.get("data") or {}).get("items") or []
    out = []
    for it in items:
        parsed = _parse_item(it)
        if not parsed or not parsed["id"]:
            continue
        raw = json.dumps(it, ensure_ascii=False)
        if _is_lottery(parsed["text"]) or _is_lottery(raw):
            logger.debug(f"[XArknightsUID·B站] 跳过中奖类动态 {parsed['id']}")
            continue
        out.append(parsed)
    return out[:limit]


def _state_path():
    from gsuid_core.data_store import get_res_path

    d = get_res_path() / "ArknightsUID"
    d.mkdir(parents=True, exist_ok=True)
    return d / "bili_last.json"


def _load_state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(state: dict):
    try:
        _state_path().write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning(f"[XArknightsUID·B站] 保存状态失败: {e}")


async def _download(session, url: str) -> bytes | None:
    try:
        headers = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}
        async with session.get(url, headers=headers, ssl=CTX,
                               timeout=aiohttp.ClientTimeout(total=25)) as r:
            if r.status != 200:
                return None
            return await r.read()
    except Exception:
        return None


def _build_msg(item: dict, head: str):
    from gsuid_core.segment import MessageSegment

    body = item["text"] if len(item["text"]) <= 220 else item["text"][:220] + "…"
    parts = [MessageSegment.text(f"{head}\n{body}\n{item['url']}")]
    return parts


async def _send_item(sub, item: dict, session):
    from gsuid_core.segment import MessageSegment

    body = item["text"] if len(item["text"]) <= 220 else item["text"][:220] + "…"
    msg = [MessageSegment.text(f"[明日方舟 · B站动态]\n{body}\n{item['url']}")]
    for u in item["images"]:
        raw = await _download(session, u)
        if raw:
            msg.append(MessageSegment.image(raw))
        await asyncio.sleep(0.3)
    await sub.send(msg)


async def check_bili_update() -> int:
    """检查并推送新动态，返回推送条数"""
    datas = await gs_subscribe.get_subscribe(TASK_NAME)
    if not datas:
        return 0
    items = await fetch_latest(10)
    if not items:
        return 0

    state = _load_state()
    seen = set(state.get("ids") or [])
    last_ts = int(state.get("ts") or 0)
    now = int(time.time())

    def _fresh(it):
        if it["id"] in seen:
            return False
        ts = it.get("ts") or 0
        if not ts:                      # 拿不到时间就不推（宁漏勿错）
            return False
        if last_ts and ts <= last_ts - 60:
            return False
        return now - ts <= 48 * 3600    # 只推 48 小时内的

    new_items = [i for i in items if _fresh(i)]

    if not seen:                       # 首次运行只记录，不刷屏
        _save_state({"ids": [i["id"] for i in items], "ts": int(time.time())})
        logger.info(f"[XArknightsUID·B站] 首次运行，记录 {len(items)} 条动态")
        return 0
    if not new_items:
        return 0

    logger.info(f"[XArknightsUID·B站] 发现 {len(new_items)} 条新动态")
    async with aiohttp.ClientSession() as session:
        for item in new_items:
            for sub in datas:
                try:
                    await _send_item(sub, item, session)
                    await asyncio.sleep(random.uniform(1, 2))
                except Exception as e:
                    logger.warning(f"[XArknightsUID·B站] 推送失败: {e}")

    _save_state({"ids": [i["id"] for i in items[:30]] + list(seen - {i["id"] for i in items})[:30],
                 "ts": int(time.time())})
    return len(new_items)


@sv_bili.on_command(("动态", "B站动态"))
async def bili_preview(bot: Bot, ev: Event):
    items = await fetch_latest(3)
    if not items:
        return await bot.send("没取到 B 站动态，可能被风控了，稍后再试")
    async with aiohttp.ClientSession() as session:
        for item in items:
            await _send_item(bot, item, session)
            await asyncio.sleep(0.5)


# ---------------------------------------------------------------- 扫码登录
QR_GEN = "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
QR_POLL = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll"
_LOGIN_TASK: dict = {"task": None}


def _qr_png(url: str) -> bytes:
    import io

    import qrcode

    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def _poll_login(bot: Bot, key: str, max_seconds: int = 180):
    """轮询扫码状态，成功后保存 cookie"""
    try:
        deadline = time.time() + max_seconds
        async with aiohttp.ClientSession() as session:
            while time.time() < deadline:
                await asyncio.sleep(2)
                async with session.get(
                    QR_POLL,
                    params={"qrcode_key": key},
                    headers={"User-Agent": UA},
                    ssl=CTX,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as r:
                    data = await r.json(content_type=None)
                    cookies = {}
                    if r.cookies:
                        for k, m in r.cookies.items():
                            cookies[k] = m.value
                code = ((data.get("data") or {}).get("code"))
                if code == 0:
                    keep = {}
                    for k in ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid"):
                        if k in cookies:
                            keep[k] = cookies[k]
                    if not keep.get("SESSDATA"):
                        await bot.send("登录成功但没拿到 SESSDATA，请重试")
                        return
                    save_cookie(keep)
                    _WBI_CACHE["mixin"] = ""      # 换登录态后重置缓存
                    await bot.send(
                        "B站登录成功 ✅\n"
                        f"UID：{keep.get('DedeUserID', '?')}\n"
                        "之后抓动态会带登录态，风控概率大幅降低。"
                    )
                    logger.info(f"[XArknightsUID·B站] 登录成功 uid={keep.get('DedeUserID')}")
                    return
                if code == 86038:
                    await bot.send("二维码已过期，请重新发送 arkB站登录")
                    return
                if code == 86090:
                    await bot.send("已扫码，请在手机上确认登录…")
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.warning(f"[XArknightsUID·B站] 扫码轮询异常: {e}")
    finally:
        _LOGIN_TASK["task"] = None


@sv_bili_login.on_command(("B站登录",))
async def bili_login(bot: Bot, ev: Event):
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                QR_GEN,
                headers={"User-Agent": UA, "Referer": "https://www.bilibili.com/"},
                ssl=CTX,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                data = await r.json(content_type=None)
    except Exception as e:
        return await bot.send(f"获取二维码失败：{e}")

    d = data.get("data") or {}
    if not d.get("url") or not d.get("qrcode_key"):
        return await bot.send(f"获取二维码失败：{data.get('message')}")

    from gsuid_core.segment import MessageSegment

    png = _qr_png(d["url"])
    await bot.send([
        MessageSegment.text("请用 B 站手机客户端扫码登录（3 分钟内有效）"),
        MessageSegment.image(png),
    ])

    old = _LOGIN_TASK.get("task")
    if old and not old.done():
        old.cancel()
    _LOGIN_TASK["task"] = asyncio.create_task(_poll_login(bot, d["qrcode_key"]))


@sv_bili_logout.on_command(("B站退出登录",))
async def bili_logout(bot: Bot, ev: Event):
    had = bool(load_cookie())
    clear_cookie()
    _WBI_CACHE["mixin"] = ""
    if had:
        return await bot.send("已退出 B 站登录，抓动态改回匿名模式")
    return await bot.send("当前本来就没有登录 B 站")
