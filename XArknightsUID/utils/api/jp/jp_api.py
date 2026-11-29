"""明日方舟日服（Yostar JP）API 封装

基于 arkprts 库（PyPI: arkprts，MIT），日服登录链路：
    YostarAuth("jp") -> send_email_code(邮箱) -> get_token_from_email_code(邮箱, 验证码)
    得到持久化的 yostar_uid + yostar_token，之后用 login_with_token 恢复会话，
    Client.get_raw_data() 拉取玩家完整数据（account/syncData）。

与国服（森空岛 Cred/Token）是完全独立的两套凭证。
"""
from __future__ import annotations

import json
import time

from gsuid_core.logger import logger

try:
    import arkprts
except ImportError as _e:  # pragma: no cover
    arkprts = None  # type: ignore
    _ARKPRTS_IMPORT_ERR = _e
else:
    _ARKPRTS_IMPORT_ERR = None

JP_SERVER = "jp"

# 理智恢复间隔（秒）：明日方舟每 6 分钟恢复 1 点理智
AP_REGEN_SECONDS = 360


def arkprts_available() -> bool:
    return arkprts is not None


def _require_arkprts():
    if arkprts is None:
        raise RuntimeError("未安装 arkprts 库，请先执行：uv pip install arkprts")


def _make_auth():
    _require_arkprts()
    return arkprts.YostarAuth(JP_SERVER)


async def send_email_code(email: str) -> None:
    """向邮箱发送 Yostar 登录验证码"""
    auth = _make_auth()
    await auth.send_email_code(email)


async def get_token_from_code(email: str, code: str) -> tuple[str, str]:
    """用邮箱 + 验证码换取 (yostar_uid, yostar_token)，该 token 可持久化长期使用"""
    auth = _make_auth()
    return await auth.get_token_from_email_code(email, code)


async def fetch_player_raw(yostar_uid: str, yostar_token: str) -> dict:
    """用持久化 token 登录日服并拉取玩家完整数据（raw JSON: account/syncData）"""
    auth = _make_auth()
    await auth.login_with_token(yostar_uid, yostar_token)
    client = arkprts.Client(auth=auth, assets=False)
    raw = await client.get_raw_data()
    logger.info(f"[XArknightsUID·日服] 拉取玩家数据成功, yostar_uid={yostar_uid}")
    return raw


def calc_current_ap(status: dict) -> tuple[int, int, int]:
    """计算当前理智值。

    返回 (当前理智, 最大理智, 距离回满剩余秒数)。
    ap 为 lastApAddTime（上次理智增长/结算）时刻的理智底值；
    之后每 6 分钟自然恢复 1 点（AP_REGEN_SECONDS）。
    """
    ap = int(status.get("ap", 0) or 0)
    max_ap = int(status.get("maxAp", 0) or 0)
    last_ap_add = int(status.get("lastApAddTime", 0) or 0)
    if last_ap_add > 10_000_000_000:
        last_ap_add //= 1000
    base = last_ap_add
    if base <= 0:
        return ap, max_ap, 0
    now = int(time.time())
    add = max(0, (now - base)) // AP_REGEN_SECONDS
    current = min(max_ap, ap + add) if max_ap else ap + add
    remain_sec = 0
    if max_ap and current < max_ap:
        remain_sec = (max_ap - current) * AP_REGEN_SECONDS - ((now - base) % AP_REGEN_SECONDS)
        remain_sec = max(0, remain_sec)
    return current, max_ap, remain_sec


# ============================================================
# Yostar 账号中心网页通道（日服抽卡记录）
# 参考 myrtle（github.com/Eltik/myrtle）：account_portal_login + game/gachas。
#
# 注意：日服账号中心是 account.yostar.co.jp（国际服是 account.yo-star.com，
# 韩服 account.yostar.kr）——用户账号在哪个服就用哪个域名。
#
# 登录路径：官方网页登录 POST /api/user/auth {account, code} 用邮箱验证码
# 直接换取网页 session（YSSID cookie，长期有效）。验证码与 yostarplat
# get-auth 共用同一封邮件验证码。
# 抽卡记录：GET /api/game/gachas?key=ark&index=N&size=50（YSSID 鉴权）。
# ============================================================

YOSTAR_SDK_BASE = "https://jp-sdk-api.yostarplat.com"   # 日服 yostarplat SDK（登录/换 token）
YOSTAR_PORTAL_BASE = "https://account.yostar.co.jp"     # 日服 Yostar 账号中心（含抽卡记录）
GACHA_PAGE_SIZE = 50


async def _yostarplat_request(endpoint: str, body: dict) -> dict:
    """调日服 yostarplat，带官方签名头。返回完整 JSON（Code != 200 抛错）。"""
    _require_arkprts()
    from arkprts.auth import generate_yostarplat_headers

    import aiohttp

    payload = json.dumps(body, separators=(",", ":"))
    headers = generate_yostarplat_headers(payload, server="jp")
    async with aiohttp.ClientSession() as s:
        async with s.post(
            f"{YOSTAR_SDK_BASE}/{endpoint}", data=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=25)
        ) as r:
            data = await r.json()
    if data.get("Code") != 200:
        raise RuntimeError(f"yostarplat {endpoint} 失败: {data}")
    return data


async def get_email_token(email: str, code: str) -> str:
    """邮箱验证码 -> email_token（一次性凭证，用于换游戏 token 与网页 session）"""
    data = await _yostarplat_request("yostar/get-auth", {"Account": email, "Code": code})
    token = (data.get("Data") or {}).get("Token")
    if not token:
        raise RuntimeError(f"yostar/get-auth 未返回 token: {data}")
    return token


async def _yostar_platform_login(email: str, email_token: str) -> tuple[str, str]:
    """email_token -> (yostar_uid, yostar_token)，游戏登录凭证（长期有效）"""
    data = await _yostarplat_request(
        "user/login",
        {
            "CheckAccount": 0,
            "Geetest": {
                "CaptchaID": None,
                "CaptchaOutput": None,
                "GenTime": None,
                "LotNumber": None,
                "PassToken": None,
            },
            "OpenID": email,
            "Secret": "",
            "Token": email_token,
            "Type": "yostar",
            "UserName": email,
        },
    )
    ui = (data.get("Data") or {}).get("UserInfo") or {}
    uid, token = str(ui.get("ID") or ""), str(ui.get("Token") or "")
    if not uid or not token:
        raise RuntimeError(f"yostarplat user/login 未返回凭证: {data}")
    return uid, token


async def portal_login(email: str, code: str) -> tuple[str, str]:
    """官方网页登录：邮箱验证码 -> (YSSID, YSSID.sig)

    POST /api/user/auth {account, code}。日服成功后通过 Set-Cookie 下发
    YSSID / YSSID.sig（抽卡记录 API 的鉴权 cookie），响应体 data.token 仅作
    fallback（非 YSSID 本身）。
    """
    import aiohttp
    import json

    body = {"account": email, "code": code}
    headers = {
        "Content-Type": "application/json",
        "Lang": "ja",
        "Accept": "application/json, text/plain, */*",
        "Origin": YOSTAR_PORTAL_BASE,
        "Referer": f"{YOSTAR_PORTAL_BASE}/login",
    }
    async with aiohttp.ClientSession() as s:
        async with s.post(
            f"{YOSTAR_PORTAL_BASE}/api/user/auth",
            json=body,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=25),
        ) as r:
            txt = await r.text()
            try:
                j = json.loads(txt)
            except Exception:
                j = {}

    # 优先取 Set-Cookie 里的 YSSID / YSSID.sig
    yssid = yssid_sig = None
    if hasattr(r.headers, "getall"):
        set_cookies = r.headers.getall("Set-Cookie", [])
        for sc in set_cookies:
            part = sc.split(";", 1)[0].strip()
            if "=" in part:
                k, v = part.split("=", 1)
                k = k.strip()
                if k == "YSSID":
                    yssid = v
                elif k == "YSSID.sig":
                    yssid_sig = v
    if not yssid:
        yssid = next((c.value for c in r.cookies.values() if c.key == "YSSID"), None)
    if not yssid_sig:
        yssid_sig = next((c.value for c in r.cookies.values() if c.key == "YSSID.sig"), None)
    data = j.get("data") or {}
    if isinstance(data, dict):
        if not yssid:
            yssid = data.get("token") or data.get("YSSID")
        if not yssid_sig:
            yssid_sig = data.get("sig") or data.get("YSSID.sig") or ""
    if not yssid:
        raise RuntimeError(f"Yostar 账号中心登录失败（未获取 YSSID）: {txt[:200]}")
    logger.info(
        f"[XArknightsUID·日服] 网页登录成功: yssid={'有' if yssid else '无'} "
        f"yssid_sig={'有' if yssid_sig else '无'} 来源={('Set-Cookie' if 'YSSID' in str(set_cookies[0]) else 'fallback') if set_cookies else 'fallback'}"
    )
    return yssid, yssid_sig or ""


async def full_jp_login(email: str, code: str) -> dict:
    """完整日服登录：一次验证码换取 游戏 token + 账号中心网页 session（YSSID）

    - 游戏侧：yostarplat get-auth（email_token）→ user/login（游戏 token）
    - 网页侧：POST /api/user/auth {account, code}（同一封邮件验证码）→ YSSID
    网页侧失败不阻塞游戏登录（YSSID 为 None，抽卡记录不可用）。

    返回 {"yostar_uid", "yostar_token", "yssid", "yssid_sig"}
    """
    email_token = await get_email_token(email, code)
    yostar_uid, yostar_token = await _yostar_platform_login(email, email_token)
    try:
        yssid, yssid_sig = await portal_login(email, code)
    except Exception as e:
        logger.warning(f"[XArknightsUID·日服] 账号中心登录失败（不影响游戏登录）: {e}")
        yssid, yssid_sig = None, None
    logger.info(
        f"[XArknightsUID·日服] 完整登录成功, yostar_uid={yostar_uid}"
        f", portal={'有' if yssid else '无'}"
    )
    return {
        "yostar_uid": yostar_uid,
        "yostar_token": yostar_token,
        "yssid": yssid,
        "yssid_sig": yssid_sig,
    }


async def fetch_gacha_records(yssid: str, yssid_sig: str) -> list[dict]:
    """用 YSSID cookie 拉取日服全部抽卡记录

    流程（参照 arknights-gacha 网站实现，已确认可工作）：
    1. GET /api/game/gacha-types?key=ark 拿卡池类型列表
    2. 对每个 type：GET /api/game/gachas?key=ark&index=N&size=100&type=T 分页
    3. 响应以 code==0 判断成功（非 HTTP 状态码）；停止条件 rows 为空或达 count
    """
    import aiohttp
    from urllib.parse import quote

    base = YOSTAR_PORTAL_BASE
    cookie = f"YSSID={yssid}; YSSID.sig={yssid_sig or yssid}"
    headers = {
        "lang": "ja",
        "Accept": "application/json, text/plain, */*",
        "Origin": base,
        "Referer": f"{base}/game-info?game=ark",
    }
    records: list[dict] = []
    async with aiohttp.ClientSession() as s:
        # 1. 卡池类型
        async with s.get(
            f"{base}/api/game/gacha-types?key=ark",
            headers={**headers, "Cookie": cookie},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as r:
            try:
                jt = await r.json()
            except Exception:
                jt = {}
        if jt.get("code") != 0:
            raise RuntimeError(f"gacha-types 失败 code={jt.get('code')}: {jt}")
        types = (jt.get("data") or {}).get("types") or []
        logger.info(f"[XArknightsUID·日服] 卡池类型数: {len(types)}")
        if not types:
            return []

        # 2. 每个类型分页拉取
        for t in types:
            type_str = t if isinstance(t, str) else str((t or {}).get("type", t))
            index = 1
            fetched = 0
            total = None
            while True:
                url = (
                    f"{base}/api/game/gachas?key=ark&index={index}"
                    f"&size=100&type={quote(type_str)}"
                )
                async with s.get(
                    url,
                    headers={**headers, "Cookie": cookie},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as r:
                    try:
                        jg = await r.json()
                    except Exception:
                        jg = {"code": r.status, "raw": (await r.text())[:160]}
                if jg.get("code") != 0:
                    if jg.get("code") in (401, 403):
                        raise RuntimeError(f"抽卡记录拉取失败（会话失效）: {jg}")
                    logger.warning(f"[XArknightsUID·日服] 类型 {type_str} 第{index}页失败: {jg}")
                    break
                d = jg.get("data") or {}
                rows = d.get("rows") or []
                if total is None:
                    total = d.get("count", 0)
                records.extend(rows)
                fetched += len(rows)
                if not rows or (total and fetched >= total):
                    break
                index += 1
    logger.info(f"[XArknightsUID·日服] 抽卡记录拉取成功: {len(records)} 条")
    return records
