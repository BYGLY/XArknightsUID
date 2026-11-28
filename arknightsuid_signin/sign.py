import asyncio
import random
from collections.abc import Sequence
from copy import deepcopy
from datetime import datetime

from gsuid_core.logger import logger

from ..arknightsuid_config.ark_config import ArkConfig
from ..utils.ark_api import ark_skd_api
from ..utils.batch_report import collect
from ..utils.database.models import ArknightsUser

private_msg_list = {}
group_msg_list = {}
already = 0


# ============================================================
# 手动签到（单用户）
# ============================================================
async def sign_in(ark_uid: str) -> str:
    logger.info(f"[ARK签到] {ark_uid} 开始执行签到")
    # 获得签到信息
    sign_info = await ark_skd_api.get_sign_info(ark_uid)
    # 初步校验数据
    if isinstance(sign_info, int):
        logger.warning(f"[ARK签到] {ark_uid} 出错, 请检查森空岛Cred是否过期!")
        return "签到失败...请检查森空岛Cred是否过期!"
    # 检测是否已签到
    for calendar in sign_info.calendar:
        if calendar.available:
            break
    else:
        logger.info(f"[ARK签到] {ark_uid} 该用户今日已签到,跳过...")
        global already
        already += 1
        # 获取今天和月初的日期,计算漏签次数
        day_of_month = datetime.now().day
        special_count = 0
        count = 0
        for calendar in sign_info.calendar:
            special_count += 1 if calendar.type_ == "first" else 0
            done = calendar.done
            if done is True:
                count += 1
        sign_missed = day_of_month - count + special_count
        return f"今日已签到!本月漏签次数:{sign_missed}"

    # 进行一次签到
    sign_data = await ark_skd_api.skd_sign(uid=ark_uid)
    # 检测数据
    if isinstance(sign_data, int):
        logger.warning(f"[ARK签到] {ark_uid} 出错, 请检查森空岛Cred是否过期!")
        return "ark签到失败...请检查森空岛Cred是否过期!"
    # 获取签到奖励物品,拿旧的总签到天数 + 1 为新的签到天数,再 -1 即为今日奖励物品的下标
    getitem = sign_data.awards
    get_im = ""
    for award in getitem:
        get_im = f"本次ark签到获得{award.resource.name}x{award.count}"
    # 签到后计算漏签次数
    new_sign_info = await ark_skd_api.get_sign_info(ark_uid)
    # 校验数据
    if isinstance(new_sign_info, int):
        logger.warning(f"[ARK签到] {ark_uid} 出错, 请检查森空岛Cred是否过期!")
        return "签到失败...请检查森空岛Cred是否过期!"
    # 获取今天和月初的日期,计算漏签次数
    day_of_month = datetime.now().day
    special_count = 0
    count = 0
    for calendar in new_sign_info.calendar:
        special_count += 1 if calendar.type_ == "first" else 0
        done = calendar.done
        if done is True:
            count += 1
    sign_missed = day_of_month - count + special_count
    im = f"ark签到成功!\n{get_im}\n本月漏签次数:{sign_missed}"
    logger.info(f"[ARK签到] {ark_uid} 签到完成, 结果: ark签到成功, 漏签次数: {sign_missed}")
    return im


# ============================================================
# 只读检测：该 UID 今日是否已签到（自动签到预筛选用，不执行签到）
# ============================================================
async def check_already_signed(ark_uid: str) -> bool:
    try:
        sign_info = await ark_skd_api.get_sign_info(ark_uid)
    except Exception as e:
        logger.warning(f"[ARK签到] {ark_uid} 检测签到状态失败: {e}")
        return False
    if isinstance(sign_info, int):
        return False
    for calendar in sign_info.calendar:
        if calendar.available:
            return False
    return True


# ============================================================
# 签到（失败自动重试，仿 EndUID do_sign_in_with_result）
# ============================================================
async def sign_in_with_retry(ark_uid: str, max_retries: int = 3, retry_delay: float = 1.5) -> str:
    msg = ""
    for attempt in range(1, max_retries + 1):
        msg = await sign_in(ark_uid)
        if not msg.startswith(("ark签到失败", "签到失败", "网络有点忙")):
            return msg
        if attempt < max_retries:
            logger.warning(
                f"[ARK签到] {ark_uid} 签到失败，第{attempt}/{max_retries}次，{retry_delay}s后重试"
            )
            await asyncio.sleep(retry_delay)
    return msg


# ============================================================
# 聚合单个用户签到结果到推送列表
# gid == "on"：私聊推送；否则 gid 为群号（群推送）
# ============================================================
async def collect_sign_msg(bot_id: str, ark_uid: str, gid: str, qid: str, im: str):
    collect(
        private_msg_list,
        group_msg_list,
        bot_id=bot_id,
        uid=ark_uid,
        gid=gid,
        qid=qid,
        msg=im,
        simple=ArkConfig.get_config("SignReportSimple").data,
        fail_prefix=("ark签到失败", "网络有点忙"),
    )


async def single_daily_sign(bot_id: str, ark_uid: str, gid: str, qid: str):
    im = await sign_in(ark_uid)
    await collect_sign_msg(bot_id, ark_uid, gid, qid, im)


# ============================================================
# 自动签到（仿 EndUID end_auto_sign）
# 筛选启用用户 -> 跳过今日已签 -> 逐个签到（失败重试）-> 聚合推送列表
# ============================================================
async def auto_sign_all() -> dict:
    global already
    private_msg_list.clear()
    group_msg_list.clear()
    user_list: Sequence[ArknightsUser] = await ArknightsUser.get_all_user()
    logger.info(f"[ARK签到] 共有{len(user_list)}个已绑定用户")
    candidate = [u for u in user_list if u.sign_switch != "off" and u.uid is not None]
    logger.info(f"[ARK签到] {len(candidate)}个用户启用签到，开始检测今日已签")
    pending = []
    for user in candidate:
        if await check_already_signed(user.uid):
            continue
        pending.append(user)
    logger.info(f"[ARK签到] {len(pending)}个用户待签到")
    if not pending:
        return {"private_msg_list": deepcopy(private_msg_list), "group_msg_list": deepcopy(group_msg_list)}
    for idx, user in enumerate(pending):
        im = await sign_in_with_retry(user.uid)
        await collect_sign_msg(user.bot_id, user.uid, user.sign_switch, user.user_id, im)
        if idx + 1 < len(pending):
            delay = 50 + random.randint(3, 45)
            logger.info(f"[ARK签到] 已签到{idx + 1}个用户，等待{delay}秒进行下一次签到")
            await asyncio.sleep(delay)
    result = {
        "private_msg_list": deepcopy(private_msg_list),
        "group_msg_list": deepcopy(group_msg_list),
    }
    private_msg_list.clear()
    group_msg_list.clear()
    logger.info(result)
    return result


# ============================================================
# 原有 daily_sign 已移除：与 auto_sign_all 逻辑重复且从未被调用
# ============================================================
