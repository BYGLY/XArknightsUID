"""森空岛检票状态文件管理（仿签到 sign_state）

1. checking_state.json：防止检票任务重复执行（定时触发与手动"全部检票"并发时只跑一次），
   并在 gscore 重启后检测未完成的检票任务。
2. check_switch.json：用户级自动检票开关（{uid: "on"/"off"}），
   不占用数据库字段，避免与 EndUID 共享表发生迁移。
"""
import json
from datetime import datetime
from typing import Literal, Optional

from gsuid_core.data_store import get_res_path
from gsuid_core.logger import logger

STATE_FILE = get_res_path() / "XArknightsUID" / "checking_state.json"
SWITCH_FILE = get_res_path() / "XArknightsUID" / "check_switch.json"

CheckType = Literal["auto", "manual"]


class CheckingState:
    """检票状态管理类"""

    # ---------------- 防重状态 ----------------
    @staticmethod
    def is_checking() -> bool:
        """检查是否正在检票"""
        return STATE_FILE.exists()

    @staticmethod
    def get_state() -> Optional[dict]:
        if not STATE_FILE.exists():
            return None
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"[ARK检票状态] 读取状态文件失败: {e}")
            return None

    @staticmethod
    def set_state(check_type: CheckType):
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "type": check_type,
            "start_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
            logger.info(f"[ARK检票状态] 创建状态文件: type={check_type}")
        except Exception as e:
            logger.error(f"[ARK检票状态] 创建状态文件失败: {e}")

    @staticmethod
    def clear_state():
        if STATE_FILE.exists():
            try:
                STATE_FILE.unlink()
                logger.info("[ARK检票状态] 删除状态文件（检票已完成）")
            except Exception as e:
                logger.error(f"[ARK检票状态] 删除状态文件失败: {e}")

    @staticmethod
    def should_resume() -> bool:
        if not STATE_FILE.exists():
            return False

        state = CheckingState.get_state()
        if not state:
            return False

        try:
            start_time = datetime.strptime(
                state["start_time"], "%Y-%m-%d %H:%M:%S"
            )
            elapsed = (datetime.now() - start_time).total_seconds()

            if elapsed > 86400:
                logger.warning(
                    f"[ARK检票状态] 状态文件已过期（{elapsed / 3600:.1f}小时），清除"
                )
                CheckingState.clear_state()
                return False

            logger.info(
                f"[ARK检票状态] 发现未完成的检票任务: "
                f"type={state['type']}, elapsed={elapsed / 60:.1f}分钟"
            )
            return True
        except Exception as e:
            logger.error(f"[ARK检票状态] 检查状态文件时出错: {e}")
            return False

    # ---------------- 用户级自动检票开关 ----------------
    @staticmethod
    def get_switch(uid: str) -> str:
        """获取用户自动检票开关，默认开启"""
        try:
            if not SWITCH_FILE.exists():
                return "on"
            with open(SWITCH_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get(uid, "on")
        except Exception as e:
            logger.error(f"[ARK检票状态] 读取检票开关失败: {e}")
            return "on"

    @staticmethod
    def set_switch(uid: str, value: str):
        SWITCH_FILE.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if SWITCH_FILE.exists():
            try:
                with open(SWITCH_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data[uid] = value
        try:
            with open(SWITCH_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.info(f"[ARK检票状态] 用户 {uid} 自动检票已{'开启' if value == 'on' else '关闭'}")
        except Exception as e:
            logger.error(f"[ARK检票状态] 写入检票开关失败: {e}")


checking_state = CheckingState()
