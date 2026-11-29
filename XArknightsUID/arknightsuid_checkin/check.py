import asyncio
import random
from collections.abc import Sequence
from copy import deepcopy

from gsuid_core.logger import logger

from ..arknightsuid_config.ark_config import ArkConfig
from ..utils.ark_api import ark_skd_api
from ..utils.batch_report import collect
from ..utils.database.models import ArknightsUser
from .check_state import checking_state

private_msg_list = {}
group_msg_list = {}

GAME_ID_ARKNIGHTS = "1"


def _parse_checked(info) -> bool:
    """从检票状态 dict 解析明日方舟是否已检票（gameId=1 的 checked 字段）"""
    if not isinstance(info, dict):
        return False
    for item in info.get("list") or []:
        if str(item.get("gameId")) == GAME_ID_ARKNIGHTS:
            return bool(item.get("checked"))
    return False


# ============================================================
# 手动检票（单用户）
# ============================================================
async def check_in(ark_uid: str) -> str:
    logger.info(f"[ARK检票] {ark_uid} 开始执行检票")
    info = await ark_skd_api.get_checkin_info(ark_uid)
    if isinstance(info, int):
        logger.warning(f"[ARK检票] {ark_uid} 出错, 请检查森空岛Cred是否过期!")
        return "检票失败...请检查森空岛Cred是否过期!"
    if _parse_checked(info):
        logger.info(f"[ARK检票] {ark_uid} 该用户今日已检票,跳过...")
        return "今日已检票!"
    result = await ark_skd_api.skd_checkin(ark_uid)
    if isinstance(result, int):
        if result == 10001:
            logger.info(f"[ARK检票] {ark_uid} 重复检票,视为已检票")
            return "今日已检票!"
        logger.warning(f"[ARK检票] {ark_uid} 出错, 请检查森空岛Cred是否过期!")
        return "检票失败...请检查森空岛Cred是否过期!"
    logger.info(f"[ARK检票] {ark_uid} 检票完成")
    return "登岛检票成功!"


# ============================================================
# 只读检测：该 UID 今日是否已检票（自动检票预筛选用，不执行检票）
# ============================================================
async def check_already_checked(ark_uid: str) -> bool:
    try:
        info = await ark_skd_api.get_checkin_info(ark_uid)
    except Exception as e:
        logger.warning(f"[ARK检票] {ark_uid} 检测检票状态失败: {e}")
        return False
    if isinstance(info, int):
        return False
    return _parse_checked(info)


# ============================================================
# 检票（失败自动重试）
# ============================================================
async def check_in_with_retry(ark_uid: str, max_retries: int = 3, retry_delay: float = 1.5) -> str:
    msg = ""
    for attempt in range(1, max_retries + 1):
        msg = await check_in(ark_uid)
        if not msg.startswith(("检票失败", "网络有点忙")):
            return msg
        if attempt < max_retries:
            logger.warning(
                f"[ARK检票] {ark_uid} 检票失败，第{attempt}/{max_retries}次，{retry_delay}s后重试"
            )
            await asyncio.sleep(retry_delay)
    return msg


# ============================================================
# 聚合单个用户检票结果到推送列表
# gid == "on"：私聊推送；否则 gid 为群号（群推送）
# ============================================================
async def collect_check_msg(bot_id: str, ark_uid: str, gid: str, qid: str, im: str):
    collect(
        private_msg_list,
        group_msg_list,
        bot_id=bot_id,
        uid=ark_uid,
        gid=gid,
        qid=qid,
        msg=im,
        simple=ArkConfig.get_config("CheckReportSimple").data,
        fail_prefix=("检票失败", "网络有点忙"),
    )


# ============================================================
# 自动检票（仿签到 auto_sign_all）
# 筛选启用用户 -> 跳过今日已检 -> 逐个检票（失败重试）-> 聚合推送列表
# ============================================================
async def auto_check_all() -> dict:
    private_msg_list.clear()
    group_msg_list.clear()
    user_list: Sequence[ArknightsUser] = await ArknightsUser.get_all_user()
    logger.info(f"[ARK检票] 共有{len(user_list)}个已绑定用户")
    candidate = [
        u
        for u in user_list
        if u.uid is not None and checking_state.get_switch(u.uid) != "off"
    ]
    logger.info(f"[ARK检票] {len(candidate)}个用户启用检票，开始检测今日已检")
    pending = []
    for user in candidate:
        if await check_already_checked(user.uid):
            continue
        pending.append(user)
    logger.info(f"[ARK检票] {len(pending)}个用户待检票")
    if not pending:
        return {
            "private_msg_list": deepcopy(private_msg_list),
            "group_msg_list": deepcopy(group_msg_list),
        }
    for idx, user in enumerate(pending):
        im = await check_in_with_retry(user.uid)
        await collect_check_msg(user.bot_id, user.uid, user.sign_switch, user.user_id, im)
        if idx + 1 < len(pending):
            delay = 50 + random.randint(3, 45)
            logger.info(f"[ARK检票] 已检票{idx + 1}个用户，等待{delay}秒进行下一次检票")
            await asyncio.sleep(delay)
    result = {
        "private_msg_list": deepcopy(private_msg_list),
        "group_msg_list": deepcopy(group_msg_list),
    }
    private_msg_list.clear()
    group_msg_list.clear()
    logger.info(result)
    return result
