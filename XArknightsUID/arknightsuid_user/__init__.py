from gsuid_core.bot import Bot
from gsuid_core.models import Event
from gsuid_core.sv import SV

from ..utils.database.models import ArknightsBind, ArknightsJpBind
from ..utils.message import send_diff_msg

# from .draw_user_card import get_user_card

sv_user_config = SV("ark用户管理", pm=2)
sv_user_add = SV("ark用户添加")
sv_user_info = SV("ark用户信息")
# sv_user_help = SV('ark绑定帮助')


# @sv_user_info.on_fullmatch((f'绑定信息'))
# async def send_bind_card(bot: Bot, ev: Event):
#     await bot.logger.info('ark开始执行[查询用户绑定状态]')
#     uid_list = await get_user_card(ev.bot_id, ev.user_id)
#     await bot.logger.info('ark[查询用户绑定状态]完成!等待图片发送中...')
#     await bot.send(uid_list)


@sv_user_info.on_command(("绑定uid", "切换uid", "删除uid", "解绑uid"))
async def send_link_uid_msg(bot: Bot, ev: Event):
    await bot.logger.info("开始执行[绑定/解绑用户信息]")
    qid = ev.user_id
    await bot.logger.info(f"[绑定/解绑]UserID: {qid}")

    ark_uid = ev.text.strip()
    if ark_uid and not ark_uid.isdigit():
        return await bot.send("你输入了错误的格式!")

    if "绑定" in ev.command:
        data = await ArknightsBind.insert_uid(qid, ev.bot_id, ark_uid, ev.group_id)
        return await send_diff_msg(
            bot,
            data,
            {
                0: f"绑定ARK_UID{ark_uid}成功!",
                -1: f"ARK_UID{ark_uid}的位数不正确!",
                -2: f"ARK_UID{ark_uid}已经绑定过了!",
                -3: "你输入了错误的格式!",
            },
        )
    elif "切换" in ev.command:
        if not ark_uid:
            return await bot.send("请带上要切换的 UID，例如「ark切换uid 481617362」；发送「ark查看」可查看全部 UID")
        # 日服 UID：切到日服（统一当前 UID 体系）
        jp_bind = await ArknightsJpBind.get_data_by_user(qid, ev.bot_id)
        if jp_bind is not None and jp_bind.uid == ark_uid:
            await ArknightsJpBind.set_current(qid, ev.bot_id, True)
            return await bot.send(f"切换成功！当前 UID: {ark_uid}（日服）")
        # 国服 UID：只要该 UID 在国服绑定列表中，就切到国服（并重置日服当前）
        uid_list = await ArknightsBind.get_uid_list_by_game(qid, ev.bot_id)
        if ark_uid in (uid_list or []):
            if jp_bind is not None:
                await ArknightsJpBind.set_current(qid, ev.bot_id, False)
            data = await ArknightsBind.switch_uid_by_game(qid, ev.bot_id, ark_uid)
            # 0 = 切换成功；-3 = 国服仅此一个 UID（同样视为切换成功）
            if data in (0, -3):
                return await bot.send(f"切换成功！当前 UID: {ark_uid}")
            return await bot.send(f"切换失败，请稍后再试（{data}）")
        # 不在任何绑定列表
        return await bot.send(f"尚未绑定该 UID {ark_uid}，发送「ark查看」可查看全部 UID")
    else:
        data = await ArknightsBind.delete_uid(qid, ev.bot_id, ark_uid)
        return await send_diff_msg(
            bot,
            data,
            {
                0: f"删除ARK_UID{ark_uid}成功!",
                -1: f"该ARK_UID{ark_uid}不在已绑定列表中!",
            },
        )
