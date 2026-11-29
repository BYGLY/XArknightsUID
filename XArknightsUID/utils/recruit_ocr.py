"""公开招募截图 OCR（本地 RapidOCR，不联网）。"""
import io
import re
from difflib import SequenceMatcher

_ENGINE = None


def _get_engine():
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _ENGINE = RapidOCR()
    return _ENGINE


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401

        return True
    except Exception:
        return False


def _norm(text: str) -> str:
    t = (text or "").strip()
    t = t.replace("★", "").replace("☆", "")
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"^[·•\.\-]+", "", t)
    t = re.sub(r"[0-9０-９]+$", "", t)
    return t


def ocr_texts(img_bytes: bytes) -> list[str]:
    """识别图片文字，返回文本行（按识别顺序）"""
    import numpy as np
    from PIL import Image

    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    arr = np.array(img)
    result, _ = _get_engine()(arr)
    return [str(x[1]) for x in (result or []) if len(x) > 1 and x[1]]


def match_tags(texts: list[str], canon: list[str]) -> list[str]:
    """把 OCR 文本匹配到标准标签；返回去重后的标签列表"""
    alias: dict[str, str] = {}
    for tag in canon:
        alias[_norm(tag)] = tag
        # 游戏内职业显示为「先锋干员」等
        if tag.endswith("干员") or tag in ("近卫", "狙击", "重装", "医疗", "辅助", "术师", "特种", "先锋"):
            alias.setdefault(_norm(tag + "干员"), tag)
    found: list[str] = []
    for raw in texts:
        t = _norm(raw)
        if not t:
            continue
        hit = alias.get(t)
        if hit is None:
            best, best_ratio = None, 0.0
            for a, tag in alias.items():
                if len(t) < 2 or len(a) < 2:
                    continue
                ratio = SequenceMatcher(None, t, a).ratio()
                if ratio > best_ratio:
                    best, best_ratio = tag, ratio
            if best_ratio >= 0.7:
                hit = best
        if hit and hit not in found:
            found.append(hit)
    return found
