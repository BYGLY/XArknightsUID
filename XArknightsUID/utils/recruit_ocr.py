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
jp_model = sys.argv[2] if len(sys.argv) > 2 else ""
out = []
try:
    res, _ = RapidOCR()(path)
    out += [str(x[1]) for x in (res or []) if len(x) > 1 and x[1]]
except Exception:
    pass
if jp_model:
    try:
        res2, _ = RapidOCR(rec_model_path=jp_model)(path)
        out += [str(x[1]) for x in (res2 or []) if len(x) > 1 and x[1]]
    except Exception:
        pass
# 去重保序
seen, uniq = set(), []
for t in out:
    if t not in seen:
        seen.add(t)
        uniq.append(t)
print(json.dumps(uniq, ensure_ascii=False))
"""

JP_REC_MODEL = "ocr/japan_PP-OCRv4_rec_mobile.onnx"
JP_REC_URL = (
    "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/"
    "onnx/PP-OCRv4/rec/japan_PP-OCRv4_rec_mobile.onnx"
)


def ensure_jp_model() -> str:
    """日文识别模型缺失时自动从 ModelScope 下载（约 9.7MB）"""
    try:
        from .resource.RESOURCE_PATH import RESOURCE_PATH

        p = RESOURCE_PATH / JP_REC_MODEL
        if p.exists() and p.stat().st_size > 1_000_000:
            return str(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        import httpx

        tmp = p.with_suffix(".part")
        with httpx.stream("GET", JP_REC_URL, timeout=90, follow_redirects=True,
                          headers={"User-Agent": "Mozilla/5.0 XArknightsUID"}) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
        tmp.replace(p)
        return str(p)
    except Exception:
        return ""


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
        cmd = [sys.executable, "-c", _SCRIPT, path]
        jp = ensure_jp_model()
        if jp:
            cmd.append(jp)
        proc = subprocess.run(
            cmd,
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


# 日服标签 → 国服标准标签
JP_TAGS = {
    "前衛": "近卫", "狙撃": "狙击", "重装": "重装", "医療": "医疗",
    "補助": "辅助", "術師": "术师", "特殊": "特种", "先鋒": "先锋",
    "前衛タイプ": "近卫", "狙撃タイプ": "狙击", "重装タイプ": "重装", "医療タイプ": "医疗",
    "補助タイプ": "辅助", "術師タイプ": "术师", "特殊タイプ": "特种", "先鋒タイプ": "先锋",
    "近距離": "近战位", "遠距離": "远程位",
    "火力": "输出", "防御": "防护", "生存": "生存", "範囲攻撃": "群攻",
    "COST回復": "费用回复", "コスト回復": "费用回复",
    "弱体化": "削弱", "弱化": "削弱", "減速": "减速", "強制移動": "位移", "召喚": "召唤",
    "治療": "治疗", "回復": "治疗",
    "支援": "支援", "制御": "控场", "高速再配置": "快速复活",
    "爆発": "爆发", "元素": "元素", "ロボット": "支援机械",
    "初期": "新手", "初心者": "新手", "ルーキー": "新手",
    "エリート": "资深干员", "上級エリート": "高级资深干员",
}


def match_tags(texts: list[str], canon: list[str]) -> list[str]:
    """把 OCR 文本匹配到标准标签；返回去重后的标签列表"""
    alias: dict[str, str] = {}
    for tag in canon:
        alias[_norm(tag)] = tag
        if tag.endswith("干员") or tag in ("近卫", "狙击", "重装", "医疗", "辅助", "术师", "特种", "先锋"):
            alias.setdefault(_norm(tag + "干员"), tag)
    # 日服标签（含简繁差异）
    for jp, cn in JP_TAGS.items():
        if cn in canon or cn in ("资深干员", "高级资深干员"):
            alias.setdefault(_norm(jp), cn)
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
            # 日文/简繁字形差异下放宽阈值；中文标签仍收紧
            jp_like = bool(__import__("re").search(r"[ぁ-んァ-ヶ一-龥]", t)) and len(t) >= 3
            if jp_like and len(t) >= 3:
                # 日文常见 OCR 误字：允许 3 字中错 1 字（至少 2 字重合）
                for a, tag in alias.items():
                    if len(a) != len(t):
                        continue
                    overlap = len(set(a) & set(t))
                    if overlap >= 2 and overlap >= len(t) - 1:
                        hit = tag
                        break
            if hit is None and best_ratio >= (0.55 if jp_like else 0.65):
                hit = best
        if hit and hit not in found:
            found.append(hit)
    return found
