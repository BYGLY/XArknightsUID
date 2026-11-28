"""明日方舟角色信息卡（HTML 渲染）

数据来自森空岛 ``get_game_player_info``，渲染交给 ``arknightsuid_card.render_utils``。
资源兜底顺序：skinpack → chararts（带 ``(Texture2D)`` 前缀的皮肤图）→ 立绘/头像，
因为 COS 上 ``skinpack`` / ``char_avatar`` 目录可能是空的。
"""
import base64
from datetime import datetime
from io import BytesIO
from pathlib import Path

from gsuid_core.logger import logger
from gsuid_core.utils.error_reply import get_error
from msgspec import json as msgjson
from PIL import Image

from ..arknightsuid_card.render_utils import image_to_base64, render_html
from ..utils.ark_api import ark_skd_api
from ..utils.resource.RESOURCE_PATH import (
    CHARARTS_PATH,
    PLAYER_PATH,
    SKINPACK_PATH,
)

TEMPLATE_PATH = Path(__file__).parent / "templates"
TEXT_PATH = Path(__file__).parent / "texture2D"

ART_HEIGHT = 640


def _fmt_ts(ts: int | None) -> str:
    if not ts:
        return "-"
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return "-"


def _pretty_stage(progress: str | None) -> str:
    if not progress:
        return "-"
    return progress.replace("main_", "").replace("_", "-")


def _art_candidates(char_id: str, skin_id: str) -> list[Path]:
    """按优先级列出可能的立绘文件"""
    skin = skin_id.replace("@", "_")
    return [
        SKINPACK_PATH / f"{skin}b.png",
        CHARARTS_PATH / f"(Texture2D){skin}b.png",
        CHARARTS_PATH / f"(Texture2D){char_id}_1b.png",
        CHARARTS_PATH / f"(Texture2D){char_id}_1.png",
    ]


def _art_base64(char_id: str, skin_id: str) -> str:
    """立绘：找得到就裁切压缩成 WebP data URL，找不到返回空串（模板会跳过）"""
    for path in _art_candidates(char_id, skin_id):
        if not path.exists():
            continue
        try:
            with Image.open(path) as img:
                img = img.convert("RGBA")
                ratio = ART_HEIGHT / img.height
                resized = img.resize((max(1, int(img.width * ratio)), ART_HEIGHT))
                buf = BytesIO()
                resized.save(buf, format="WEBP", quality=82, method=4)
            return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode("utf-8")
        except Exception as e:
            logger.warning(f"[XArknightsUID·角色卡] 立绘处理失败 {path.name}: {e}")
    logger.warning(f"[XArknightsUID·角色卡] 未找到 {char_id}/{skin_id} 的立绘，卡片将不含立绘")
    return ""


def _bg_base64() -> str:
    return image_to_base64(TEXT_PATH / "bg.png", quality=80)


async def get_role_img(uid: str):
    player_info = await ark_skd_api.get_game_player_info(uid)
    if isinstance(player_info, int):
        return get_error(player_info)

    status = player_info.status

    # 落盘一份原始数据，便于排查（保留原有行为）
    try:
        PLAYER_PATH.mkdir(parents=True, exist_ok=True)
        (PLAYER_PATH / f"{status.uid}.json").write_bytes(
            msgjson.format(msgjson.encode(player_info), indent=4)
        )
    except Exception as e:
        logger.debug(f"[XArknightsUID·角色卡] 保存玩家数据失败: {e}")

    secretary = status.secretary
    context = {
        "bg": _bg_base64(),
        "art": _art_base64(secretary.charId, secretary.skinId),
        "name": status.name,
        "level": status.level,
        "uid": status.uid,
        "server": "官服",
        "resume": (status.resume or "").strip(),
        "main_stage": _pretty_stage(status.mainStageProgress),
        "char_cnt": status.charCnt,
        "skin_cnt": status.skinCnt,
        "furniture_cnt": status.furnitureCnt,
        "ap_cur": status.ap.current,
        "ap_max": status.ap.max_,
        "register": _fmt_ts(status.registerTs),
    }

    img = await render_html(TEMPLATE_PATH, "ark_role_card.html", context)
    if img is None:
        return "角色卡渲染失败，请检查服务器 Chromium 是否就绪（联系管理员）"
    return img
