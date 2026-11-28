"""签到 / 检票共用的结果聚合与推送

两个模块（arknightsuid_signin、arknightsuid_checkin）原本各有一份几乎逐字相同的
聚合、统计、推送实现，只有文案不同。这里抽成一份，文案由调用方传入，行为保持不变。
"""
from __future__ import annotations

import asyncio
import random
from copy import deepcopy

from gsuid_core.gss import gss
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gsuid_core.logger import logger

from ..arknightsuid_card.render_utils import render_html

_TEMPLATE_DIR = Path(__file__).parent / "templates"
_TZ = timezone(timedelta(hours=8))

# gid == "on" 表示私聊推送；否则 gid 是群号
PRIVATE_FLAG = "on"


def collect(
    private_msg_list: dict,
    group_msg_list: dict,
    bot_id: str,
    uid: str,
    gid: str,
    qid: str,
    msg: str,
    simple: bool,
    fail_prefix: tuple[str, ...],
) -> None:
    """把单个用户的结果并入推送列表（原地修改）"""
    if gid == PRIVATE_FLAG:
        private_msg_list.setdefault(qid, []).append(
            {"bot_id": bot_id, "uid": uid, "msg": msg}
        )
        return

    group = group_msg_list.setdefault(
        gid,
        {"bot_id": bot_id, "success": 0, "failed": 0, "push_message": ""},
    )
    at_msg = f"[CQ:at,qq={qid}] {msg}"
    if simple:
        if msg.startswith(fail_prefix + ("OK", "ok")):
            group["failed"] += 1
            group["push_message"] += "\n" + at_msg
        else:
            group["success"] += 1
    else:
        group["push_message"] += "\n" + at_msg
        group["success"] -= 1


def snapshot(private_msg_list: dict, group_msg_list: dict) -> dict:
    return {
        "private_msg_list": deepcopy(private_msg_list),
        "group_msg_list": deepcopy(group_msg_list),
    }


def summarize(result: dict, summary_prefix: str, task: str) -> str:
    private_msg_list = result["private_msg_list"]
    group_msg_list = result["group_msg_list"]
    success = sum(len(v) for v in private_msg_list.values()) + sum(
        max(g["success"], 0) for g in group_msg_list.values()
    )
    failed = sum(g["failed"] for g in group_msg_list.values())
    return f"{summary_prefix} 自动{task}完成！共{task} {success} 人，失败 {failed} 人"


async def push_to_subscribers(subscribes, text: str, task: str) -> None:
    """把汇总结果推送给订阅者（gs_subscribe）"""
    if not subscribes:
        return
    for sub in subscribes:
        try:
            await sub.send(text)
        except Exception as e:
            logger.warning(f"[ARK{task}] 订阅推送失败: {e}")
        await asyncio.sleep(0.5)


async def send_report(result: dict, task: str, failure_title: str) -> None:
    """私聊 + 群聊推送执行结果（保持原有文案与节奏）"""
    private_msg_list = result["private_msg_list"]
    group_msg_list = result["group_msg_list"]
    logger.info(f"[ARK{task}] 开始推送执行结果")

    for qid in private_msg_list:
        try:
            for bot_id in gss.active_bot:
                for single in private_msg_list[qid]:
                    await gss.active_bot[bot_id].target_send(
                        single["msg"], "direct", qid, single["bot_id"], "", ""
                    )
        except Exception as e:
            logger.warning(f"[ARK{task}] QQ {qid} 私聊推送失败: {e}")
        await asyncio.sleep(0.5)
    logger.info(f"[ARK{task}] 私聊推送完成")

    for gid in group_msg_list:
        group = group_msg_list[gid]
        if group["success"] >= 0:
            report = (
                f"{failure_title}{group['push_message']}"
                if group["push_message"] != ""
                else ""
            )
            msg_title = (
                f"森空岛今日自动{task}已完成!\n"
                f"本群共{task}成功{group['success']}人,共{task}失败{group['failed']}人。{report}"
            )
        else:
            msg_title = group["push_message"]
        try:
            for bot_id in gss.active_bot:
                await gss.active_bot[bot_id].target_send(
                    msg_title, "group", gid, group["bot_id"], "", ""
                )
            if group.get("failed", 0) > 0:
                img = await render_report_card(
                    task, str(gid), group.get("success", 0), group.get("failed", 0),
                    group.get("push_message", ""),
                )
                if img:
                    await gss.active_bot[group["bot_id"]].target_send(
                        img, "group", gid, group["bot_id"], "", ""
                    )
        except Exception as e:
            logger.warning(f"[ARK{task}] 群 {gid} 推送失败: {e}")
        await asyncio.sleep(0.5 + random.randint(1, 3))
    logger.info(f"[ARK{task}] 群聊推送完成")


async def render_report_card(task: str, gid: str, success: int, failed: int, message: str) -> bytes | None:
    ctx = {
        "task": task,
        "gid": gid,
        "success": max(success, 0),
        "failed": max(failed, 0),
        "fail_text": (message or "").strip()[:600],
        "generated": datetime.now(_TZ).strftime("%m-%d %H:%M"),
    }
    try:
        return await render_html(_TEMPLATE_DIR, "report_card.html", ctx)
    except Exception as e:
        logger.warning(f"[ARK{task}] 报告图渲染失败: {e}")
        return None
