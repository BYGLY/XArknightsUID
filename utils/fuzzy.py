"""模糊搜索 + 30 秒序号选择。"""
import time
from pathlib import Path

from gsuid_core.segment import MessageSegment

from ..arknightsuid_card.render_utils import render_html

TEMPLATE_DIR = Path(__file__).parent / "templates"
PENDING: dict[str, dict] = {}
EXPIRED: dict[str, float] = {}
TTL = 30


def key_of(ev, kind: str) -> str:
    return f"{ev.user_id}:{ev.bot_id}:{kind}"


def remember(ev, kind: str, names: list[str]):
    PENDING[key_of(ev, kind)] = {"names": names[:10], "ts": time.time(), "kind": kind}


def take(ev, kind: str, text: str) -> str | None:
    """如果发的是序号且有未过期候选，返回选中名称"""
    k = key_of(ev, kind)
    item = PENDING.get(k)
    if not item:
        return None
    if time.time() - item["ts"] > TTL:
        PENDING.pop(k, None)
        EXPIRED[k] = time.time()
        return None
    t = (text or "").strip()
    if not t.isdigit():
        return None
    idx = int(t) - 1
    names = item["names"]
    if 0 <= idx < len(names):
        PENDING.pop(k, None)
        return names[idx]
    return None


def take_any(ev) -> tuple[str, str] | None:
    """取该用户任意 kind 的待选列表，返回 (选中的名字, kind)"""
    prefix = f"{ev.user_id}:{ev.bot_id}:"
    for k, item in list(PENDING.items()):
        if not k.startswith(prefix):
            continue
        if time.time() - item["ts"] > TTL:
            PENDING.pop(k, None)
            continue
        return item["kind"], k
    return None


def pick_index(ev, keyword: str = "") -> tuple[str, str] | None:
    prefix = f"{ev.user_id}:{ev.bot_id}:"
    for k, item in list(PENDING.items()):
        if not k.startswith(prefix):
            continue
        if time.time() - item["ts"] > TTL:
            PENDING.pop(k, None)
            continue
        t = (keyword or "").strip()
        if not t.isdigit():
            continue
        idx = int(t) - 1
        names = item["names"]
        if 0 <= idx < len(names):
            PENDING.pop(k, None)
            return names[idx], item["kind"]
    return None


def has_pending(ev, kind: str) -> bool:
    k = key_of(ev, kind)
    item = PENDING.get(k)
    if not item:
        return False
    if time.time() - item["ts"] > TTL:
        PENDING.pop(k, None)
        return False
    return True


async def match(ev, raw: str, kind: str, all_names: list[str], title: str = "请选择",
                icons: dict | None = None, icon_fetcher=None, tags: dict | None = None) -> str | None:
    """精确命中返回原名；唯一模糊命中返回补全名；多个或需要选择时返回 None 并已发送列表"""
    raw = (raw or "").strip()
    if not raw:
        return None

    picked = take(ev, kind, raw)
    if picked:
        return picked

    names_unique = list(dict.fromkeys(all_names))
    if raw in names_unique:
        return raw

    # 前缀命中优先，避免「果」匹配到「球球果汁」之类
    cands = [n for n in names_unique if n.startswith(raw)]
    if not cands:
        cands = [n for n in names_unique if raw in n]
    if not cands and len(raw) >= 2:
        cands = [n for n in names_unique if n.startswith(raw[:2])]
    if not cands:
        return raw  # 交给命令自己报「没找到」
    if len(cands) == 1:
        return cands[0]
    total = len(cands)
    if total > 10:
        cands = cands[:10]
    remember(ev, kind, cands)
    icons = dict(icons or {})
    if icon_fetcher:
        try:
            extra = await icon_fetcher([n for n in cands if n not in icons])
            icons.update(extra or {})
        except Exception:
            pass
    img = await render_html(TEMPLATE_DIR, "choices.html", {
        "title": title,
        "keyword": raw,
        "items": cands,
        "icons": icons,
        "ttl": TTL,
        "total": total,
        "truncated": total > len(cands),
        "tags": tags or {},
    })
    return img  # type: ignore[return-value]


async def send_choices(bot, img, raw: str):
    await bot.send([
        MessageSegment.text(f"「{raw}」匹配到多个结果，请回复「ark选择 序号」选择（{TTL} 秒内）"),
        MessageSegment.image(img),
    ])


async def announce(bot, raw: str, resolved: str):
    """模糊补全时先提示一次：能天 → 能天使"""
    raw = (raw or "").strip()
    if raw and resolved and raw != resolved:
        await bot.send(f"「{raw}」→「{resolved}」")


def pop_expired(ev) -> bool:
    """用户有待选列表但已超时：返回一次 True 用于提示"""
    prefix = f"{ev.user_id}:{ev.bot_id}:"
    now = time.time()
    for k, ts in list(EXPIRED.items()):
        if not k.startswith(prefix):
            continue
        if now - ts > 120:
            EXPIRED.pop(k, None)
            continue
        EXPIRED.pop(k, None)
        return True
    return False


def has_any_pending(ev) -> bool:
    prefix = f"{ev.user_id}:{ev.bot_id}:"
    now = time.time()
    for k, item in list(PENDING.items()):
        if not k.startswith(prefix):
            continue
        if now - item["ts"] > TTL:
            PENDING.pop(k, None)
            continue
        return True
    return False
