"""ark卫戍 —— 森空岛「卫戍协议」战绩查询

数据来源：森空岛（zonai.skland.com）
  GET /api/ms/game/arknights/garrison/info?uid=<uid>
  鉴权链：EndUID 绑定的 hg_token → oauth2 grant → cred → /auth/refresh → token → 签名请求
"""
import gzip
import hashlib
import hmac
import json
import sqlite3
import ssl
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import urllib.request

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.render_cache import get_webp_b64
from ..arknightsuid_card.render_utils import render_html

sv_garrison = SV("ark卫戍", priority=3)

BASE = "https://zonai.skland.com"
APP_CODE = "4ca99fa6b56cc2ba"
UA_IOS = "Skland/1.21.0 (com.hypergryph.skland; build:102100065; iOS 17.6.0) Alamofire/5.7.1"
UA_AND = (
    "Mozilla/5.0 (Linux; Android 12; SM-S9280 Build/V417IR; wv) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Version/4.0 Chrome/101.0.4951.61 Mobile Safari/537.36; SKLand/1.52.1"
)
CTX = ssl._create_unverified_context()
TZ_CST = timezone(timedelta(hours=8))

TEMPLATE_DIR = Path(__file__).parent / "templates"
BAND_ICON = "https://web.hycdn.cn/arknights/game/assets/auto_chess/band_icon/{}.png"
PRTS_MEDIA = "https://media.prts.wiki/{}/{}/{}"


def _prts_url(fname: str) -> str:
    import hashlib
    import urllib.parse

    md5 = hashlib.md5(fname.encode("utf-8")).hexdigest()
    return PRTS_MEDIA.format(md5[0], md5[:2], urllib.parse.quote(fname))


def _mode_color(mode: str) -> str:
    """单人规程等级配色：1-4 黄、5-8 橙、9-15 红、16-20 深红"""
    import re as _re

    if "极速" in mode:
        return "#e8f4f2"
    m = _re.search(r"(\d+)", mode or "")
    if not m:
        return "#ff5a5a"
    lv = int(m.group(1))
    if lv <= 4:
        return "#e8b64c"
    if lv <= 8:
        return "#f08a2d"
    if lv <= 15:
        return "#ff4d4d"
    return "#c62828"


def _trophy_level(cnt: int) -> int:
    for lv, need in enumerate((10, 30, 60, 100, 150, 200, 300), start=1):
        if cnt < need:
            return lv
    return 8
BOND_ICON = "https://web.hycdn.cn/arknights/game/assets/auto_chess/bond_icon/{}.png"

HELP = (
    "【卫戍协议战绩】直接发送 ark卫戍 即可查询森空岛绑定的账号战绩。\n"
    "需要先用 ark登录 绑定森空岛账号。"
)


def _db_path() -> Path:
    from gsuid_core.data_store import get_res_path

    return get_res_path() / "GsData.db"


def _http(url, headers, method="GET", data=None):
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=25, context=CTX) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode())


def _hg_token() -> str | None:
    try:
        con = sqlite3.connect(_db_path())
        row = con.execute(
            "select hg_token from EndUser where hg_token is not null "
            "order by last_cred_request_time desc limit 1"
        ).fetchone()
        con.close()
        return row[0] if row else None
    except Exception as e:
        logger.warning(f"[XArknightsUID·卫戍] 读取绑定失败: {e}")
        return None


_AUTH_CACHE: dict[str, tuple[float, str, str]] = {}
AUTH_TTL = 300          # 5 分钟内复用 cred/token，避免频繁刷新触发掉登录


def _cred_and_token() -> tuple[str | None, str | None]:
    hg = _hg_token()
    if not hg:
        return None, None
    hit = _AUTH_CACHE.get(hg)
    if hit and time.time() - hit[0] < AUTH_TTL:
        return hit[1], hit[2]
    g = _http(f"https://as.hypergryph.com/user/oauth2/v2/grant",
              {"User-Agent": UA_IOS, "Content-Type": "application/json;charset=utf-8"},
              "POST", json.dumps({"appCode": APP_CODE, "token": hg, "type": 0}).encode())
    if g.get("status") != 0:
        return None, None
    c = _http(f"{BASE}/api/v1/user/auth/generate_cred_by_code",
              {"User-Agent": UA_IOS, "Content-Type": "application/json;charset=utf-8"},
              "POST", json.dumps({"kind": 1, "code": g["data"]["code"]}).encode())
    cred = (c.get("data") or {}).get("cred")
    if not cred:
        return None, None
    t = _http(f"{BASE}/api/v1/auth/refresh",
              {"cred": cred, "User-Agent": UA_IOS, "Content-Type": "application/json"})
    token = (t.get("data") or {}).get("token")
    if token:
        _AUTH_CACHE[hg] = (time.time(), cred, token)
    return cred, token


def _signed_get(token, cred, path, query=""):
    ts = str(int(time.time()))
    hdr = {"platform": "1", "timestamp": ts, "dId": "", "vName": "1.21.0"}
    s = path + query + ts + json.dumps(hdr, separators=(",", ":"))
    sig = hashlib.md5(hmac.new(token.encode(), s.encode(), hashlib.sha256).hexdigest().encode()).hexdigest()
    url = BASE + path + (("?" + query) if query else "")
    return _http(url, {
        "User-Agent": UA_AND, "Accept-Encoding": "gzip", "Content-Type": "application/json",
        "cred": cred, "timestamp": ts, "sign": sig, "vName": "1.21.0", "dId": "", "platform": "1",
    })


def _bind_uid(token, cred):
    b = _signed_get(token, cred, "/api/v1/game/player/binding")
    for app in (b.get("data") or {}).get("list", []):
        if app.get("appCode") != "arknights":
            continue
        for x in app.get("bindingList", []):
            return x.get("uid"), x.get("nickName"), x.get("isOfficial")
    return None, None


_RES_CACHE: dict[str, tuple[float, dict]] = {}


def _resource_maps(token, cred, uid) -> dict:
    """拉取 resource 接口的静态字典（策略/盟约/称号名称与图标），带 1 小时缓存"""
    key = str(uid)
    hit = _RES_CACHE.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    maps = {"band": {}, "bond": {}, "title": {}}
    try:
        r = _signed_get(token, cred, "/api/ms/game/arknights/garrison/resource", f"uid={uid}")
        res = ((r.get("data") or {}).get("resources") or [{}])[0]
        for bid, info in (res.get("bandInfo") or {}).items():
            maps["band"][bid] = {"name": info.get("name"), "icon": info.get("icon")}
        for oid, info in (res.get("bondInfo") or {}).items():
            maps["bond"][oid] = {"name": info.get("name")}
        for tid, info in (res.get("titleInfo") or {}).items():
            maps["title"][tid] = info.get("name")
    except Exception as e:
        logger.warning(f"[XArknightsUID·卫戍] 资源字典获取失败: {e}")
    _RES_CACHE[key] = (time.time(), maps)
    return maps


def _fmt_time(ts) -> str:
    try:
        return datetime.fromtimestamp(int(ts), TZ_CST).strftime("%m-%d %H:%M")
    except Exception:
        return "-"


MODE_TYPE_CN = {"SINGLE": "单人", "MULTI": "联合"}
DIFF_CN = {"FUNNY": "入门", "NORMAL": "标准", "HARD": "险境", "ABYSS": "绝境", "FAST": "终极"}


def _boss_tag(record: dict) -> str:
    """只有出现隐藏首领时才标注：击破 → 隐秘核心√，未击破 → 隐秘核心×"""
    hidden = [b for b in (record.get("acBossInfo") or []) if b.get("isHidden")]
    if not hidden:
        return ""
    ok = all(b.get("isKilled") for b in hidden)
    return "　隐秘核心√" if ok else "　隐秘核心×"


TITLE_TYPE_CN = {
    "BOND": "盟约理解",
    "CHAR": "领袖挑战",
    "COIN": "资金管理",
    "DAMAGE": "人力调度",
    "EQUIP": "装备活用",
    "KILL": "补给能力",
}


def build_text(data: dict, maps: dict, server_ok: bool | None = None) -> str:
    career = data.get("career") or {}
    user = data.get("gameUserInfo") or {}
    band_map = maps.get("band") or {}
    bond_map = maps.get("bond") or {}

    def band_name(bid):
        return (band_map.get(bid) or {}).get("name", bid or "-")

    reg_s = ""
    if user.get("registerTs"):
        try:
            reg_s = datetime.fromtimestamp(int(user["registerTs"]), TZ_CST).strftime("%Y-%m-%d")
        except Exception:
            reg_s = ""

    medal = career.get("medal") or {}
    bp = career.get("bp") or {}
    single = career.get("totalSingleBattleCnt", 0) or 0
    single_win = career.get("totalSingleBattleWinCnt", 0) or 0
    multi = career.get("totalMultiBattleCnt", 0) or 0
    multi_win = career.get("totalMultiBattleWinCnt", 0) or 0

    lines = [f"【卫戍协议战绩】{user.get('name', '-')}"]
    lines.append(
        f"等级 {user.get('level', '-')}　入职 {reg_s or '-'}　"
        f"{'官服' if (server_ok if server_ok is not None else user.get('isOfficial')) else 'B服'}"
    )
    lines.append(f"规程：{career.get('mode', '-')}")
    lines.append(f"累计消耗认证：{bp.get('current', 0)}/{bp.get('count', 0)}（{career.get('bpPercent', 0)}%）")
    lines.append(f"奖杯：{career.get('totalTrophyCnt', 0)}　蚀刻章：{medal.get('current', 0)}/{medal.get('count', 0)}")
    lines.append(
        f"已获赞：{career.get('totalBeLikeCnt', 0)}　"
        f"总模拟：{single + multi}（单人 {single} / 联合 {multi}）"
    )
    lines.append(f"独立模拟：{single_win} 胜 / {single} 场　困难胜场：{career.get('totalSingleBattleHardWinCnt', 0)}")
    lines.append(f"联合模拟：{multi_win} 胜 / {multi} 场　困难胜场：{career.get('totalMultiBattleHardWinCnt', 0)}")

    # 策略（bandInfo）
    lines.append("")
    lines.append("【策略】")
    for i in (1, 2, 3):
        bid = career.get(f"top{i}BandUseId")
        if bid:
            lines.append(f"  TOP{i} {band_name(bid)}（{career.get(f'top{i}BandUseCnt', 0)} 次）")
    badges = career.get("bandBadges") or []
    if badges:
        lines.append("  特殊标识策略：" + "、".join(
            f"{band_name(b['id'])}{'（大师）' if b.get('masterVictor') else ''}" for b in badges
        ))
    if career.get("specialBandIds"):
        lines.append("  特殊策略：" + "、".join(band_name(x) for x in career["specialBandIds"]))

    # 盟约
    lines.append("")
    lines.append("【盟约】")
    for i in (1, 2, 3):
        oid = career.get(f"top{i}ActivateBondId")
        if oid:
            lines.append(f"  TOP{i} {(bond_map.get(oid) or {}).get('name', oid)}")

    # 称号
    lines.append("")
    lines.append("【称号】")
    ttc = career.get("titleTypeCnt") or {}
    if ttc:
        lines.append("  分类：" + "　".join(
            f"{TITLE_TYPE_CN.get(k, k)} {v}" for k, v in ttc.items()
        ))
    normal = career.get("normalTitles") or []
    if normal:
        lines.append("  称号总览：" + "　".join(f"{t.get('name')}×{t.get('count')}" for t in normal))
    special = career.get("specialTitles") or []
    if special:
        lines.append("  趣味称号：" + "　".join(f"{t.get('name')}×{t.get('count')}" for t in special))

    # 全部对局
    records = (data.get("history") or {}).get("records") or []
    lines.append("")
    lines.append(f"【对局记录】共 {len(records)} 局（显示最近 {min(len(records), 10)} 局）")
    for r in records[:10]:
        win = "胜" if r.get("completeState") == 1 else "负"
        boss_txt = _boss_tag(r)
        mode = r.get("mode") or ""
        mt = MODE_TYPE_CN.get(r.get("modeType", ""), r.get("modeType", ""))
        df = DIFF_CN.get(r.get("modeDifficulty", ""), r.get("modeDifficulty", ""))
        md = f"{mt}/{df}"
        lines.append(
            f"· {_fmt_time(r.get('gameEndTs'))} {mode} {md} {win}　"
            f"回合{r.get('passRound', 0)} 击杀{r.get('killCnt', 0)} 金币{r.get('coinCost', 0)}　"
            f"策略：{band_name(r.get('bandId'))}{boss_txt}"
        )
    return "\n".join(lines)


def _record_ctx(title, total, win, hard_win, seg):
    loss = max(0, total - win)
    pa, pb, pc = seg(hard_win, win - hard_win, loss)
    return {"title": title, "win": win, "total": total, "loss": loss,
            "pale": hard_win, "pa": pa, "pb": pb, "pc": pc}


async def build_card(data: dict, maps: dict, server_ok: bool | None, cred: str, token: str, uid: str) -> bytes | None:
    import aiohttp

    career = data.get("career") or {}
    user = data.get("gameUserInfo") or {}
    band_map = maps.get("band") or {}
    bond_map = maps.get("bond") or {}

    async with aiohttp.ClientSession() as session:
        async def icon(url):
            try:
                return await get_webp_b64(session, url, 200)
            except Exception:
                return ""

        avatar = ""
        if (user.get("avatar") or {}).get("url"):
            avatar = await icon(user["avatar"]["url"])

        bands = []
        for i in (1, 2, 3):
            bid = career.get(f"top{i}BandUseId")
            if not bid:
                continue
            info = band_map.get(bid) or {}
            bands.append({
                "tag": f"TOP{i}",
                "name": info.get("name") or bid,
                "count": career.get(f"top{i}BandUseCnt", 0),
                "icon": await icon(BAND_ICON.format(bid)),
            })

        badges = []
        for b in career.get("bandBadges") or []:
            bid = b.get("id")
            badges.append({"icon": await icon(BAND_ICON.format(bid)) if bid else ""})
        badges = [b for b in badges if b.get("icon")]

        bonds = []
        for i in (1, 2, 3):
            oid = career.get(f"top{i}ActivateBondId")
            if not oid:
                continue
            bonds.append({
                "tag": f"TOP{i}",
                "name": (bond_map.get(oid) or {}).get("name") or oid,
                "icon": await icon(BOND_ICON.format(oid)),
            })

        trophy_cnt = career.get("totalTrophyCnt", 0) or 0
        prts = {
            "trophy": await icon(_prts_url(
                f"卫戍协议·规程_trophy_level{_trophy_level(trophy_cnt)}_icon.png"
            )),
            "cert": await icon(_prts_url("道具_带框_卫戍认证.png")),
            "title": await icon(_prts_url("图标_卫戍协议·规程.png")),
        }

    single = career.get("totalSingleBattleCnt", 0) or 0
    single_win = career.get("totalSingleBattleWinCnt", 0) or 0
    multi = career.get("totalMultiBattleCnt", 0) or 0
    multi_win = career.get("totalMultiBattleWinCnt", 0) or 0

    def seg(a, b, c):
        total = a + b + c
        if not total:
            return 0.0, 0.0, 0.0
        pa, pb, pc = a / total * 100, b / total * 100, c / total * 100
        # 0 也保留一点点宽度，避免完全看不见
        if a == 0:
            pa = 0.8
        return round(pa, 1), round(pb, 1), round(pc, 1)

    reg = ""
    if user.get("registerTs"):
        try:
            reg = datetime.fromtimestamp(int(user["registerTs"]), TZ_CST).strftime("%Y-%m-%d")
        except Exception:
            reg = ""

    ttc = career.get("titleTypeCnt") or {}
    hex_order = ["COIN", "EQUIP", "KILL", "DAMAGE", "CHAR", "BOND"]
    hex_list = [{"k": TITLE_TYPE_CN.get(k, k), "v": ttc.get(k, 0)} for k in hex_order if k in ttc]
    hex_max = max([h["v"] for h in hex_list], default=0) or 1

    ctx = {
        "avatar": avatar,
        "level": user.get("level", "-"),
        "name": "Dr." + (user.get("name") or "-"),
        "server": ("官服" if (server_ok if server_ok is not None else user.get("isOfficial")) else "B服"),
        "register": reg or "-",
        "uid": uid,
        "trophies": career.get("totalTrophyCnt", 0),
        "trophy_icon": prts["trophy"],
        "cert_icon": prts["cert"],
        "bp_current": (career.get("bp") or {}).get("current", 0),
        "mode": career.get("mode", "-"),
        "mode_color": _mode_color(career.get("mode", "")),
        "title_icon": prts["title"],
        "medal": (career.get("medal") or {}).get("current", 0),
        "medal_total": (career.get("medal") or {}).get("count", 0),
        "likes": career.get("totalBeLikeCnt", 0),
        "total_games": single + multi,
        "records": [
            _record_ctx("独立模拟", single, single_win, career.get("totalSingleBattleHardWinCnt", 0) or 0, seg),
            _record_ctx("联合模拟", multi, multi_win, career.get("totalMultiBattleHardWinCnt", 0) or 0, seg),
        ],
        "bands": bands,
        "badges": badges,
        "bonds": bonds,
        "hex": hex_list,
        "hex_max": hex_max,
        "titles": career.get("normalTitles") or [],
        "fun": career.get("specialTitles") or [],
        "generated": datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "garrison_card.html", ctx)


async def _query() -> str:
    cred, token = _cred_and_token()
    if not cred or not token:
        return "没有找到森空岛绑定，请先发送 ark登录 绑定账号。"
    uid, nick, is_official = _bind_uid(token, cred)
    if not uid:
        return "绑定里没有找到明日方舟官服角色。"
    r = _signed_get(token, cred, "/api/ms/game/arknights/garrison/info", f"uid={uid}")
    if r.get("code") != 0:
        return f"查询失败：{r.get('message') or r.get('code')}"
    data = r.get("data") or {}
    maps = _resource_maps(token, cred, uid)
    return build_text(data, maps, is_official), data, maps, is_official, cred, token, uid


@sv_garrison.on_command(("卫戍", "卫戍协议", "卫戍协议战绩", "卫戍战绩", "协议战绩"), block=True)
async def ark_garrison(bot: Bot, ev: Event):
    text = (ev.text or "").strip()
    if text in ("帮助", "help", "?"):
        return await bot.send(HELP)
    try:
        res = await _query()
        if isinstance(res, str):
            return await bot.send(res)
        text, data, maps, is_official, cred, token, uid = res
    except Exception as e:
        logger.error(f"[XArknightsUID·卫戍] 查询失败: {e}")
        return await bot.send(f"查询出错：{e}")

    try:
        img = await build_card(data, maps, is_official, cred, token, uid)
    except Exception as e:
        logger.error(f"[XArknightsUID·卫戍] 渲染失败: {e}")
        img = None
    if img:
        return await bot.send(img)
    return await bot.send(text)
