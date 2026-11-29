"""森空岛签到状态文件管理（仿 EndUID sign_state）

防止签到任务重复执行（定时触发与手动"全部签到"并发时只跑一次），
并在 gscore 重启后检测未完成的签到任务。
"""
import json
from datetime import datetime
from typing import Literal, Optional

from gsuid_core.data_store import get_res_path
from gsuid_core.logger import logger

STATE_FILE = get_res_path() / "XArknightsUID" / "signing_state.json"

SignType = Literal["auto", "manual"]


class SigningState:
    """签到状态管理类"""

    @staticmethod
    def is_signing() -> bool:
        """检查是否正在签到"""
        return STATE_FILE.exists()

    @staticmethod
    def get_state() -> Optional[dict]:
        if not STATE_FILE.exists():
            return None
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"[ARK签到状态] 读取状态文件失败: {e}")
            return None

    @staticmethod
    def set_state(sign_type: SignType):
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "type": sign_type,
            "start_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
            logger.info(f"[ARK签到状态] 创建状态文件: type={sign_type}")
        except Exception as e:
            logger.error(f"[ARK签到状态] 创建状态文件失败: {e}")

    @staticmethod
    def clear_state():
        if STATE_FILE.exists():
            try:
                STATE_FILE.unlink()
                logger.info("[ARK签到状态] 删除状态文件（签到已完成）")
            except Exception as e:
                logger.error(f"[ARK签到状态] 删除状态文件失败: {e}")

    @staticmethod
    def should_resume() -> bool:
        if not STATE_FILE.exists():
            return False

        state = SigningState.get_state()
        if not state:
            return False

        try:
            start_time = datetime.strptime(
                state["start_time"], "%Y-%m-%d %H:%M:%S"
            )
            elapsed = (datetime.now() - start_time).total_seconds()

            if elapsed > 86400:
                logger.warning(
                    f"[ARK签到状态] 状态文件已过期（{elapsed / 3600:.1f}小时），清除"
                )
                SigningState.clear_state()
                return False

            logger.info(
                f"[ARK签到状态] 发现未完成的签到任务: "
                f"type={state['type']}, elapsed={elapsed / 60:.1f}分钟"
            )
            return True
        except Exception as e:
            logger.error(f"[ARK签到状态] 检查状态文件时出错: {e}")
            return False


signing_state = SigningState()
