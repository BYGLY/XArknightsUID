"""XArknightsUID · ark日服抽卡 渲染

版式参照社区黑盒统计：头部 + 三栏统计 + 按卡池分段的抽卡时间线。
每条记录：{charId, charName, star, poolId, poolName, at}
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
from gsuid_core.logger import logger

from ..arknightsuid_card.prts_avatar import get_char_avatar_b64
from ..arknightsuid_card.render_utils import render_html
from ..utils.api.jp.name_map import enrich, get_name_map

TEMPLATE_PATH = Path(__file__).parent / "templates"

# 日服卡池名 → 国服卡池名（日服晚于国服开放，两边名字不同，无法自动对齐）
# 对照来源：游戏内「寻访记录」页面 + PRTS 卡池一览，持续补充
POOL_CN: dict[str, str] = {
    "死火より出づ": "自火中归还",
}


_CN_POOLS: list[dict] | None = None
_CN_DATE = None


def _load_cn_pools() -> list[dict]:
    global _CN_POOLS, _CN_DATE
    if _CN_POOLS is None:
        try:
            import json as _json
            from gsuid_core.data_store import get_res_path

            p = get_res_path() / "XArknightsUID" / "pool_cn.json"
            _CN_POOLS = _json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"[XArknightsUID·日服] 国服卡池表载入失败: {e}")
            _CN_POOLS = []
    return _CN_POOLS


def _parse_period_start(period: str):
    import re as _re

    m = _re.search(r"(\d{4})[年-](\d{1,2})[月-](\d{1,2})", period or "")
    if not m:
        return None
    return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=TZ_CST)


def _clean_pool(name: str) -> str:
    """去掉池名前面的图片文件名残留，如「76 04.png 标准选调」→「标准选调」"""
    import re as _re

    return _re.sub(r"^[\w\s.\-]+\.png\s*", "", name or "").strip()


def _match_cn_pool(jp_name: str, jp_start, six_names: list[str]) -> str | None:
    """按 UP 六星重合度 + 档期滞后（日服晚于国服约 5 个月）匹配国服池名"""
    best, best_score = None, 0
    for item in _load_cn_pools():
        ups = item.get("up") or []
        if not ups:
            continue
        overlap = len(set(ups) & set(six_names))
        if not overlap:
            continue
        start = _parse_period_start(item.get("period", ""))
        score = overlap * 10
        if start and jp_start:
            lag = (jp_start - start).days
            if 60 <= lag <= 260:
                score += 3
        if score > best_score:
            best, best_score = item, score
    return _clean_pool(best["pool"]) if best else None


def _pool_name(jp: str) -> str:
    cn = POOL_CN.get(jp)
    return f"{cn}（{jp}）" if cn else jp
TZ_CST = timezone(timedelta(hours=8))

# 卡池 ID 前缀 → 统计分类
BUCKETS = (
    ("SPECIAL_", "限定"),
    ("LIMITED_", "限定"),
    ("LINKAGE_", "限定"),
    ("CLASSIC_", "中坚"),
    ("NORMAL_", "标准"),
    ("NORM_", "标准"),
    ("SINGLE_", "标准"),
    ("BOOT_", "新手"),
    ("COLLAB_", "联动"),
    ("LINKAGE_", "联动"),
)


def _bucket(pool_id: str, pool_name: str = "") -> str:
    for prefix, label in BUCKETS:
        if (pool_id or "").startswith(prefix):
            return label
    name = pool_name or ""
    if "連合" in name or "コラボ" in name:
        return "联动"
    if "セレクト" in name or "限定" in name:
        return "限定"
    return "其他"


def _ts(at) -> int:
    try:
        v = int(at or 0)
    except (TypeError, ValueError):
        return 0
    return v // 1000 if v > 10_000_000_000 else v


def _fmt_ts(at, fmt: str = "%Y-%m-%d") -> str:
    ts = _ts(at)
    if not ts:
        return "-"
    try:
        return datetime.fromtimestamp(ts, TZ_CST).strftime(fmt)
    except (ValueError, OSError):
        return "-"


_RARITY: dict[str, int] | None = None


def _rarity_table() -> dict[str, int]:
    """本地 gamedata 的 charId → 星级（rarity 是 0 基，+1 才是游戏星级）"""
    global _RARITY
    if _RARITY is None:
        try:
            from gsuid_core.data_store import get_res_path

            p = get_res_path() / "ArknightsUID" / "resource" / "gamedata" / "character_table.json"
            data = json.loads(p.read_text(encoding="utf-8"))
            _RARITY = {
                k: int(v.get("rarity") or 0) + 1
                for k, v in data.items()
                if isinstance(v, dict) and v.get("rarity") is not None
            }
            logger.info(f"[XArknightsUID·日服] 干员星级表已载入: {len(_RARITY)} 条")
        except Exception as e:
            logger.warning(f"[XArknightsUID·日服] 星级表载入失败: {e}")
            _RARITY = {}
    return _RARITY


_NAME_RARITY: dict[str, int] = {}


def _parse_start(at):
    ts = _ts(at)
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(ts, TZ_CST)
    except (ValueError, OSError):
        return None


def _star(r: dict) -> int:
    """星级查三处：本地 gamedata → PRTS 日文名映射 → 接口原始 star"""
    table = _rarity_table()
    cid = r.get("charId") or ""
    if cid in table:
        return table[cid]
    if r.get("prts_star"):
        return int(r["prts_star"])
    raw = str(r.get("star") or "0").strip().rstrip("星")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


# 保底计数分组：限定与标准寻访互通，中坚、联动、新手各自独立
PITY_GROUP = {
    "限定": "main",
    "标准": "main",
    "中坚": "mid",
    "联动": "collab",
    "新手": "newbie",
    "其他": "other",
}


def _bar_class(pulls: int) -> str:
    if pulls <= 20:
        return "good"
    if pulls <= 50:
        return "mid"
    return "bad"


async def _avatar(session, r: dict) -> str:
    return await get_char_avatar_b64(
        r.get("charId") or "", session, name=r.get("charName") or ""
    )


async def draw_gacha_card(bind, records: list[dict]) -> bytes:
    global _NAME_RARITY
    try:
        jm = await get_name_map()
        # 接口给的是日文名，用日文名查 PRTS 星级（新干员本地表里没有时兜底）
        _NAME_RARITY = {k: v.get("rarity", 0) for k, v in jm.items() if v.get("rarity")}
    except Exception as e:
        logger.warning(f"[XArknightsUID·日服] PRTS 星级表载入失败: {e}")

    try:
        records = await enrich(records)   # 日文名 → 中文名（头像按中文名取）
    except Exception as e:
        logger.warning(f"[XArknightsUID·日服] 名称映射失败: {e}")

    records = [r for r in records if isinstance(r, dict)]

    # 接口返回的是「新→旧」，且同一十连的多条记录共享同一个 at（批次时间）。
    # 先整体反转，再做稳定排序，才能保证同一批次内的先后顺序正确。
    records.reverse()
    records.sort(key=lambda r: _ts(r.get("at")))

    # 按卡池分组（保持出现顺序，倒序展示最新的池）
    grouped: dict[str, list[dict]] = {}
    for r in records:
        grouped.setdefault(r.get("poolId") or "?", []).append(r)

    async with aiohttp.ClientSession() as session:
        total = len(records)
        six_total = sum(1 for r in records if _star(r) >= 6)
        five_total = sum(1 for r in records if _star(r) == 5)

        # 顶部三栏
        stat_map: dict[str, dict] = {}
        for r in records:
            b = _bucket(r.get("poolId") or "", r.get("poolName") or "")
            s = stat_map.setdefault(b, {"name": b, "pulls": 0, "six": 0, "pity": 0})
            s["pulls"] += 1
            s["pity"] += 1
            if _star(r) >= 6:
                s["six"] += 1
                s["pity"] = 0
        order = ["限定", "标准", "中坚", "联动", "新手", "其他"]
        stats = []
        for name in order:
            if name in stat_map:
                s = stat_map[name]
                rate = f"{s['six'] / s['pulls'] * 100:.1f}%" if s["pulls"] else "0%"
                pity = s.get("pity", 0)
                prob = 2 if pity <= 50 else 2 + (pity - 50) * 2
                stats.append({**s, "rate": rate, "avg": "-", "prob": min(prob, 100)})

        # 卡池时间线：抽数按「保底分组」累计，而不是按单个卡池
        counters: dict[str, int] = {}
        six_pulls: dict[int, int] = {}
        for r in records:
            grp = r.get("poolId") or "?"   # 按池内计数（用户口径：池内第 N 发出货）
            counters[grp] = counters.get(grp, 0) + 1
            if _star(r) >= 6:
                six_pulls[id(r)] = counters[grp]
                counters[grp] = 0

        pools = []
        for pid, rows in reversed(list(grouped.items())):
            sixes = [r for r in rows if _star(r) >= 6]
            timeline = []
            fives_buf: list[str] = []
            since = 0
            for r in rows:
                since += 1
                if _star(r) >= 6:
                    timeline.append(
                        {
                            "name": r.get("charName") or "",
                            "avatar": await _avatar(session, r),
                            "pulls": since,
                            "bar": _bar_class(since),
                            "width": min(100, max(8, round(since / 60 * 100))),
                            "date": _fmt_ts(r.get("at"), "%m-%d %H:%M:%S"),
                            "fives": fives_buf,
                        }
                    )
                    since = 0
                    fives_buf = []
                elif _star(r) == 5:
                    fives_buf.append(await _avatar(session, r))
            timeline.reverse()   # 新的在上，最旧的压在最下面
            top_six = [
                {"name": r.get("charName") or "", "avatar": await _avatar(session, r)}
                for r in sixes[:10]
            ]
            jp_name = rows[0].get("poolName") or pid
            six_names = [r.get("charName") or "" for r in sixes]
            jp_start = _parse_start(rows[0].get("at"))
            cn = None if jp_name in POOL_CN else _match_cn_pool(jp_name, jp_start, six_names)
            display = POOL_CN.get(jp_name) or cn
            pools.append(
                {
                    "name": f"{display}（{jp_name}）" if display else jp_name,
                    "count": len(rows),
                    "six": len(sixes),
                    "start": _fmt_ts(rows[0].get("at"), "%m.%d"),
                    "end": _fmt_ts(rows[-1].get("at"), "%m.%d"),
                    "top_six": top_six,
                    "timeline": timeline,
                }
            )
            if len(pools) >= 8:
                break

        latest_six = next((r for r in reversed(records) if _star(r) >= 6), None)
        user_avatar = await _avatar(session, latest_six) if latest_six else ""

    context = {
        "nickname": getattr(bind, "nickname", "") or "博士",
        "uid": getattr(bind, "uid", "") or "",
        "user_avatar": user_avatar,
        "total": total,
        "jade": total * 600,
        "six": six_total,
        "five": five_total,
        "six_rate": f"{six_total / total * 100:.2f}%" if total else "0%",
        "stats": stats,
        "pools": pools,
        "generated": datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M"),
    }
    img = await render_html(TEMPLATE_PATH, "ark_gacha_card.html", context)
    if img is None:
        raise RuntimeError("抽卡记录卡片渲染返回空")
    return img
