"""EndUID 登录回复文案包装层

XArknightsUID 复用 EndUID 登录（Cred 互通），但 EndUID 回复文案固定带
"「终末地」" 标题。本包装层将 Bot 的 send 拦截，把 "「终末地」" 替换为
"「明日方舟」"，其余逻辑（登录流程、二维码、验证码校验）完全不变。
"""

from __future__ import annotations

from typing import Any, List, Optional, Union

from gsuid_core.bot import Bot
from gsuid_core.models import Event, Message

REPLACE_FROM = "「终末地」"
REPLACE_TO = "「明日方舟」"

EXPLAIN_TEXT = (
    "本登录复用「终末地」登录方式，"
    "登录一次即可在明日方舟与终末地插件中通用。"
)


def _replace_text(content: str) -> str:
    return content.replace(REPLACE_FROM, REPLACE_TO)


def _rewrite_message(message: Any) -> Any:
    """递归替换消息中的终末地标题。

    Bot.send 接受 str / bytes / List[str] / Message / List[Message]，
    这里对 str、bytes 解码后替换，对 Message 的 data 字段做同规则处理。
    """
    if isinstance(message, str):
        return _replace_text(message)
    if isinstance(message, bytes):
        return _replace_text(message.decode("utf-8", errors="ignore")).encode("utf-8")
    if isinstance(message, Message):
        if message.type in (None, "text", "at") and isinstance(
            message.data, str
        ):
            return Message(type=message.type, data=_replace_text(message.data))
        return message
    if isinstance(message, (list, tuple)):
        return [_rewrite_message(item) for item in message]
    return message


class ArkEndLoginBot:
    """包装 Bot，拦截 send 并替换文案后转发给原 Bot。"""

    def __init__(self, bot: Bot):
        object.__setattr__(self, "_orig_bot", bot)

    def __getattr__(self, name: str):
        return getattr(object.__getattribute__(self, "_orig_bot"), name)

    async def send(
        self,
        message: Union[Message, List[Message], str, bytes, List[str]],
        at_sender: bool = False,
        extra_metadata: Optional[dict] = None,
        wait_recall: bool = False,
    ) -> Optional[List[str]]:
        return await object.__getattribute__(self, "_orig_bot").send(
            _rewrite_message(message),
            at_sender=at_sender,
            extra_metadata=extra_metadata,
            wait_recall=wait_recall,
        )


async def run_end_login(
    bot: Bot,
    ev: Event,
    end_login_func,
    explain: bool = True,
):
    """执行 EndUID 登录函数，包装回复文案。

    :param end_login_func: EndUID 的 send_end_phone_login_msg / send_end_scan_login_msg
    :param explain: 是否先发送一条"复用终末地登录"的解释消息
    """
    if explain:
        await bot.send(EXPLAIN_TEXT)
    wrapped = ArkEndLoginBot(bot)
    return await end_login_func(wrapped, ev)
