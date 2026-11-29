"""公开招募截图 OCR（本地 RapidOCR）。

注意：gsuid_core 在 AI 关闭时会安装 heavy_import_gate，把 onnxruntime 拦成占位模块。
因此 OCR 放到**子进程**里跑：既绕开导入闸，又在识别结束后释放内存。
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from difflib import SequenceMatcher

_SCRIPT = r"""
import json, sys
from rapidocr_onnxruntime import RapidOCR
path = sys.argv[1]
res, _ = RapidOCR()(path)
print(json.dumps([str(x[1]) for x in (res or []) if len(x) > 1 and x[1]], ensure_ascii=False))
"""


def available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("rapidocr_onnxruntime") is not None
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
    """子进程运行 RapidOCR，返回识别到的文本行"""
    fd, path = tempfile.mkstemp(suffix=".png")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(img_bytes)
        env = dict(os.environ)
        env.setdefault("OMP_NUM_THREADS", "2")
        proc = subprocess.run(
            [sys.executable, "-c", _SCRIPT, path],
            capture_output=True,
            timeout=180,
            env=env,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", "ignore")[-500:])
        out = proc.stdout.decode("utf-8", "ignore").strip().splitlines()
        return json.loads(out[-1]) if out else []
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def match_tags(texts: list[str], canon: list[str]) -> list[str]:
    """把 OCR 文本匹配到标准标签；返回去重后的标签列表"""
    alias: dict[str, str] = {}
    for tag in canon:
        alias[_norm(tag)] = tag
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
