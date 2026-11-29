"""ark公招：公开招募标签组合计算（对齐 PRTS 计算器算法）。"""
import hashlib
import re
import time
import urllib.parse
from itertools import combinations
from pathlib import Path

import httpx
from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..arknightsuid_card.render_utils import render_html

sv_ark_recruit = SV("ark公招", priority=4)
TEMPLATE_DIR = Path(__file__).parent / "templates"
API = "https://m.prts.wiki/api.php"

SPECIAL = {"高级资深干员", "资深干员"}
STAR_WEIGHT = {1: 3.5}  # wiki 评分：1★ 按 3.5 计

_CACHE_TTL = 24 * 60 * 60  # 1 天
_CACHE: dict = {"ts": 0.0, "ops": {}, "tags": []}


def _avatar_url(name: str) -> str:
    fn = f"头像_{name}.png"
    md5 = hashlib.md5(fn.encode()).hexdigest()
    return f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{urllib.parse.quote(fn)}"


async def _fetch_network() -> tuple[dict[str, dict], list[str]]:
    """PRTS Cargo 拉取公开招募干员；5★ 隐性带资深、6★ 隐性带高级资深（与 wiki 一致）"""
    params = {
        "action": "cargoquery",
        "format": "json",
        "tables": "chara,char_obtain",
        "limit": "5000",
        "fields": "chara.profession,chara.position,chara.rarity,chara.tag,chara.cn,char_obtain.obtainMethod",
        "where": 'char_obtain.obtainMethod like "%公开招募%" AND chara.charIndex>0',
        "join_on": "chara._pageName=char_obtain._pageName",
    }
    async with httpx.AsyncClient(timeout=60, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 XArknightsUID"}) as c:
        r = await c.get(API, params=params)
    try:
        rows = r.json().get("cargoquery") or []
    except Exception:
        return {}, []

    ops: dict[str, dict] = {}
    tag_set: set[str] = set()
    for row in rows:
        t = row.get("title") or {}
        name = (t.get("cn") or "").strip()
        if not name:
            continue
        try:
            star = int(t.get("rarity") or 0) + 1
        except Exception:
            star = 0
        tags: set[str] = set()
        for x in (t.get("tag") or "").split():
            tags.add(x)
        for k in ("profession", "position"):
            v = (t.get(k) or "").strip()
            if v:
                tags.add(v)
        if star == 5:
            tags.add("资深干员")
        elif star == 6:
            tags.add("高级资深干员")
        methods = (t.get("obtainMethod") or "").split()
        limited = bool(methods) and all("寻访" not in m for m in methods)
        ops[name] = {"tags": tags, "star": star, "limited": limited}
        tag_set.update(x for x in tags if x not in SPECIAL)
    return ops, sorted(tag_set)


async def _fetch_data(force: bool = False) -> tuple[dict[str, dict], list[str]]:
    """1 天内存缓存；拉取失败回退上次成功数据"""
    now = time.time()
    cached_ops = _CACHE.get("ops") or {}
    cached_tags = _CACHE.get("tags") or []
    if not force and cached_ops and now - _CACHE.get("ts", 0) < _CACHE_TTL:
        return cached_ops, cached_tags
    try:
        ops, tags = await _fetch_network()
    except Exception as e:
        logger.warning(f"[XArknightsUID·公招] 拉取失败: {e}")
        ops, tags = {}, []
    if ops:
        _CACHE["ops"] = ops
        _CACHE["tags"] = tags
        _CACHE["ts"] = now
        logger.info(f"[XArknightsUID·公招] 数据已刷新：{len(ops)} 名干员 / {len(tags)} 个标签")
        return ops, tags
    if cached_ops:
        logger.warning("[XArknightsUID·公招] 使用缓存数据（拉取失败）")
        return cached_ops, cached_tags
    return {}, []


def _split_tags(raw: str) -> list[str]:
    parts = re.split(r"[\s,，、/]+", raw or "")
    return [p for p in (x.strip() for x in parts) if p]


def _subsets(items: list[str]) -> list[tuple[str, ...]]:
    """所有非空子集，按元素个数从多到少"""
    out: list[tuple[str, ...]] = []
    for size in range(len(items), 0, -1):
        out.extend(combinations(items, size))
    return out


def _sort_rows(rows: list[dict]) -> list[dict]:
    def rank(row: dict) -> int:
        tags = set(row["tag_tuple"])
        if "高级资深干员" in tags:
            return 0
        if "资深干员" in tags:
            return 1
        if len(tags) >= 2:
            return 2
        return 3

    rows.sort(key=lambda r: (
        rank(r),
        -len(r["tag_tuple"]) if rank(r) == 2 else 0,
        -r["score"],
        len(r["ops"]),
    ))
    return rows


def _calc_rows(ops: dict[str, dict], selected: list[str]) -> list[dict]:
    """wiki 算法：对每个选中标签的子集 r，收集「标签集包含 r」的干员；6★ 要求 r 含高级资深"""
    rows: list[dict] = []
    sel_set = set(selected)
    for r in _subsets(selected):
        rset = set(r)
        members = []
        for name, op in ops.items():
            if not rset <= op["tags"]:
                continue
            if op["star"] == 6 and "高级资深干员" not in rset:
                continue
            members.append((name, op))
        if not members:
            continue
        members.sort(key=lambda x: (-x[1]["star"], x[0]))
        weights = [STAR_WEIGHT.get(o["star"], o["star"]) for _, o in members]
        score = sum(weights) / len(weights)
        rows.append({"tag_tuple": r, "ops": members, "score": score})
    return _sort_rows(rows)


# 标签配色分组（渲染用）
_TAG_ORDER = {"hi": 0, "senior": 1, "blue": 2, "purple": 3, "": 4, "gray": 5}

PURPLE_TAGS = {"控场", "爆发", "支援", "快速复活", "位移", "召唤", "元素", "削弱", "特种"}


def _tag_kind(tag: str) -> str:
    if tag == "高级资深干员":
        return "hi"
    if tag == "资深干员":
        return "senior"
    if tag == "支援机械":
        return "blue"
    if tag == "新手":
        return "gray"
    if tag in PURPLE_TAGS:
        return "purple"
    return ""

RARITY_COLOR = {1: "#9fb0c6", 2: "#9be59b", 3: "#8fd2ff", 4: "#b18cff", 5: "#ffd489", 6: "#ff8a5c"}


async def _render(selected: list[str], rows: list[dict], all_tags: list[str]) -> bytes:
    ctx = {
        "tags": [
            {"k": t, "kind": _tag_kind(t)}
            for t in sorted(selected, key=lambda x: _TAG_ORDER.get(_tag_kind(x), 3))
        ],
        "rows": [
            {
                "labels": [{"k": t, "kind": _tag_kind(t)} for t in row["tag_tuple"]],
                "count": len(row["ops"]),
                "ops": [
                    {
                        "name": n,
                        "avatar": _avatar_url(n),
                        "star": o["star"],
                        "stars": "★" * o["star"],
                        "color": RARITY_COLOR.get(o["star"], "#9fb0c6"),
                        "limited": o["limited"],
                    }
                    for n, o in row["ops"]
                ],
            }
            for row in rows
        ],
        "total_rows": len(rows),
        "all_tags": all_tags,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "recruit_card.html", ctx)


async def _image_bytes(ev: Event) -> bytes | None:
    """取消息里的第一张图片"""
    try:
        url = (ev.image or "").strip()
        if not url and ev.image_list:
            first = ev.image_list[0]
            url = first if isinstance(first, str) else (first or {}).get("url") or ""
        if not url:
            return None
        from gsuid_core.utils.image.image_tools import change_ev_image_to_bytes

        return await change_ev_image_to_bytes(url)
    except Exception as e:
        logger.warning(f"[XArknightsUID·公招] 图片获取失败: {e}")
        return None


def _combo_rows(ops: dict[str, dict], tags: list[str]) -> list[dict]:
    """标签超过 3 个时：枚举所有「最多 3 标签」的组合，列出各自锁定的干员"""
    from itertools import combinations

    rows: list[dict] = []
    for size in (3, 2, 1):
        for combo in combinations(tags, size):
            rset = set(combo)
            members = []
            for name, op in ops.items():
                if not rset <= op["tags"]:
                    continue
                if op["star"] == 6 and "高级资深干员" not in rset:
                    continue
                members.append((name, op))
            if not members:
                continue
            members.sort(key=lambda x: (-x[1]["star"], x[0]))
            weights = [STAR_WEIGHT.get(o["star"], o["star"]) for _, o in members]
            rows.append({"tag_tuple": combo, "ops": members,
                         "score": sum(weights) / len(weights)})
    return _sort_rows(rows)


async def _recognize(bot: Bot, ev: Event):
    """截图 OCR → 标签 → 计算渲染"""
    from ..utils.recruit_ocr import available, match_tags, ocr_texts

    if not available():
        return await bot.send("未安装 OCR 依赖（rapidocr_onnxruntime），无法识别截图")
    img = await _image_bytes(ev)
    if not img:
        return await bot.send("请把公开招募界面截图和命令一起发送，例如：ark公招识别 + 图片")
    ops, all_tags = await _fetch_data()
    if not ops:
        return await bot.send("公开招募数据获取失败，请稍后再试")
    import asyncio as _aio

    try:
        texts = await _aio.to_thread(ocr_texts, img)
    except Exception as e:
        logger.exception(f"[XArknightsUID·公招] OCR 失败: {e}")
        return await bot.send("截图识别失败，请换一张更清晰的截图重试")
    tags = match_tags(texts, all_tags + sorted(SPECIAL))
    if not tags:
        return await bot.send("未能从截图中识别出公开招募标签，请确认截图包含「职业需求」标签区域")

    rows = _calc_rows(ops, tags)
    if not rows:
        return await bot.send("识别到标签：" + "、".join(tags) + "\n但没有可锁定的干员组合")

    await bot.send("识别到标签：" + "、".join(tags))
    await bot.send(await _render(tags, rows, all_tags))


@sv_ark_recruit.on_command(("公招识别", "识别公招", "公招扫图"))
async def send_recruit_ocr(bot: Bot, ev: Event):
    await _recognize(bot, ev)


@sv_ark_recruit.on_command(("公招", "公开招募", "招募"))
async def send_recruit(bot: Bot, ev: Event):
    raw = (ev.text or "").strip()
    if not raw and (ev.image or ev.image_list):
        return await _recognize(bot, ev)
    if raw in ("刷新", "更新", "refresh"):
        ops, tags = await _fetch_data(force=True)
        if not ops:
            return await bot.send("刷新失败：公开招募数据获取失败，请稍后再试")
        return await bot.send(f"已刷新公开招募数据：{len(ops)} 名干员、{len(tags)} 个标签")

    ops, all_tags = await _fetch_data()
    if not ops:
        return await bot.send("公开招募数据获取失败，请稍后再试")

    selected = _split_tags(raw)
    if not selected:
        return await bot.send(
            "用法：ark公招 标签1 标签2 …（最多 3 个）\n可用标签：" + "、".join(all_tags + sorted(SPECIAL)) + "\n支持日文标签：前衛/狙撃/先鋒/近距離/火力/範囲攻撃/COST回復/高速再配置 等"
        )
    unknown = [t for t in selected if t not in all_tags and t not in SPECIAL]
    if unknown:
        return await bot.send(
            "无法识别的标签：" + "、".join(unknown) + "\n可用标签：" + "、".join(all_tags + sorted(SPECIAL))
        )
    if len(selected) > 3:
        return await bot.send("最多选择 3 个标签")

    rows = _calc_rows(ops, selected)
    if not rows:
        return await bot.send("没有符合条件的干员，请尝试减少标签或更换组合")
    await bot.send(await _render(selected, rows, all_tags))
