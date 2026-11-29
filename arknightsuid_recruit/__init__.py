"""ark公招：公开招募标签组合计算。"""
import hashlib
import re
import time
import urllib.parse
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
PAGE = "公开招募"

SPECIAL = {"高级资深干员": 6, "资深干员": 5}

# 内存缓存：TTL 内直接复用；拉取失败时回退到上次成功的数据（避免 PRTS 抖动）
_CACHE_TTL = 24 * 60 * 60  # 1 天
_CACHE: dict = {"ts": 0.0, "tag_ops": {}, "rarity": {}}


def _avatar_url(name: str) -> str:
    fn = f"头像_{name}.png"
    md5 = hashlib.md5(fn.encode()).hexdigest()
    return f"https://media.prts.wiki/{md5[0]}/{md5[:2]}/{urllib.parse.quote(fn)}"


async def _fetch_network() -> tuple[dict[str, set[str]], dict[str, int]]:
    """从 PRTS Cargo 表拉取公开招募干员与标签数据"""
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
        return {}, {}
    tag_ops: dict[str, set[str]] = {}
    rarity: dict[str, int] = {}
    for row in rows:
        t = row.get("title") or {}
        name = (t.get("cn") or "").strip()
        if not name:
            continue
        try:
            star = int(t.get("rarity") or 0) + 1
        except Exception:
            star = 0
        rarity[name] = star
        base_tags = set()
        for k in ("tag",):
            for x in (t.get(k) or "").split():
                base_tags.add(x)
        for k in ("profession", "position"):
            v = (t.get(k) or "").strip()
            if v:
                base_tags.add(v)
        for tg in base_tags:
            tag_ops.setdefault(tg, set()).add(name)
    return tag_ops, rarity


async def _fetch_data(force: bool = False) -> tuple[dict[str, set[str]], dict[str, int]]:
    """带 1 天内存缓存；失败时回退上次成功数据。新干员进入公招池后 TTL 到期自动可见。"""
    now = time.time()
    cached_tags = _CACHE.get("tag_ops") or {}
    cached_rarity = _CACHE.get("rarity") or {}
    if not force and cached_tags and now - _CACHE.get("ts", 0) < _CACHE_TTL:
        return cached_tags, cached_rarity
    try:
        tag_ops, rarity = await _fetch_network()
    except Exception as e:
        logger.warning(f"[XArknightsUID·公招] 拉取失败: {e}")
        tag_ops, rarity = {}, {}
    if tag_ops:
        _CACHE["tag_ops"] = tag_ops
        _CACHE["rarity"] = rarity
        _CACHE["ts"] = now
        logger.info(f"[XArknightsUID·公招] 数据已刷新：{len(rarity)} 名干员 / {len(tag_ops)} 个标签")
        return tag_ops, rarity
    if cached_tags:
        logger.warning("[XArknightsUID·公招] 使用缓存数据（拉取失败）")
        return cached_tags, cached_rarity
    return {}, {}


def _split_tags(raw: str) -> list[str]:
    parts = re.split(r"[\s,，、/]+", raw or "")
    return [p for p in (x.strip() for x in parts) if p]


def tgroups_ctx(tag_groups: list[dict]) -> list[dict]:
    out = []
    for g in tag_groups:
        out.append({
            "tags": g["tags"],
            "count": len(g["ops"]),
            "stars": [
                {"star": st, "icons": "★" * st,
                 "hint": ("需资深干员" if st == 5 else ("需高级资深干员" if st == 6 else "")),
                 "ops": [{"name": n, "avatar": _avatar_url(n)} for n in ops]}
                for st, ops in sorted(g["stars"].items(), reverse=True)
            ],
        })
    return out


async def _render(tags: list[str], tag_groups: list[dict], all_tags: list[str]) -> bytes:
    ctx = {
        "tags": [{"k": t, "special": t in SPECIAL} for t in tags],
        "has_special": any(t in SPECIAL for t in tags),
        "tag_groups": tgroups_ctx(tag_groups),
        "total": sum(len(g["ops"]) for g in tag_groups),
        "all_tags": all_tags,
        "generated": time.strftime("%Y-%m-%d %H:%M"),
    }
    return await render_html(TEMPLATE_DIR, "recruit_card.html", ctx)


@sv_ark_recruit.on_command(("公招", "公开招募", "招募"))
async def send_recruit(bot: Bot, ev: Event):
    raw = (ev.text or "").strip()
    if raw in ("刷新", "更新", "refresh"):
        tag_ops, rarity = await _fetch_data(force=True)
        if not tag_ops:
            return await bot.send("刷新失败：公开招募数据获取失败，请稍后再试")
        return await bot.send(
            f"已刷新公开招募数据：{len(rarity)} 名干员、{len(tag_ops)} 个标签"
        )
    tag_ops, rarity = await _fetch_data()
    if not tag_ops:
        return await bot.send("公开招募数据获取失败，请稍后再试")
    all_tags = sorted(tag_ops)
    tags = _split_tags(raw)
    if not tags:
        return await bot.send(
            "用法：ark公招 标签1 标签2 …（最多 3 个）\n可用标签：" + "、".join(all_tags)
        )
    unknown = [t for t in tags if t not in tag_ops and t not in SPECIAL]
    if unknown:
        return await bot.send(
            "无法识别的标签：" + "、".join(unknown) + "\n可用标签：" + "、".join(all_tags + list(SPECIAL))
        )
    if len(tags) > 3:
        return await bot.send("最多选择 3 个标签")

    normal = [t for t in tags if t not in SPECIAL]

    def rarity_filter(pool: set[str]) -> set[str]:
        if "高级资深干员" in tags:
            return {n for n in pool if rarity.get(n) == 6}
        if "资深干员" in tags:
            return {n for n in pool if rarity.get(n) == 5}
        return set(pool)  # 默认列出全部稀有度，5/6★ 由渲染标注「需资质标签」

    def make_group(label_tags: list[str], pool: set[str]) -> dict:
        pool = rarity_filter(pool)
        stars: dict[int, list[str]] = {}
        for n in sorted(pool, key=lambda x: (-rarity.get(x, 0), x)):
            stars.setdefault(rarity.get(n, 0), []).append(n)
        return {"tags": label_tags, "ops": pool, "stars": stars}

    tag_groups: list[dict] = []
    # 多标签：先出交集组，再逐个单词条组
    if len(normal) > 1:
        inter: set[str] | None = None
        for t in normal:
            inter = set(tag_ops[t]) if inter is None else (inter & tag_ops[t])
        if inter:
            g = make_group(normal, inter)
            if g["ops"]:
                tag_groups.append(g)
        for t in normal:
            g = make_group([t], set(tag_ops[t]))
            if g["ops"]:
                tag_groups.append(g)
    elif len(normal) == 1:
        g = make_group([normal[0]], set(tag_ops[normal[0]]))
        if g["ops"]:
            tag_groups.append(g)
    else:
        # 只有资质标签（资深/高资）
        g = make_group(tags, set(rarity))
        if g["ops"]:
            tag_groups.append(g)

    img = await _render(tags, tag_groups, all_tags + ["资深干员", "高级资深干员"])
    await bot.send(img)
