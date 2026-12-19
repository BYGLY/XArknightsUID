"""运行时修补 EndUID 的 token 刷新竞态。

不修改 EndUID 插件文件：由 XArknightsUID 在运行时把补丁挂到 EndUID 的 EndApi 上，
EndUID 更新/重载后后台任务会自动重新打补丁。
"""
import asyncio
import sys
import time

from gsuid_core.logger import logger

_LOCKS: dict = {}
_STATE = {"task": None}


def _find_requests_module():
    for name, mod in list(sys.modules.items()):
        if name.endswith("EndUID.utils.api.requests") and hasattr(mod, "EndApi"):
            return mod
    return None


def apply_patch() -> bool:
    mod = _find_requests_module()
    if mod is None:
        return False
    EndApi = getattr(mod, "EndApi", None)
    if EndApi is None:
        return False
    if getattr(EndApi, "_xark_token_patch", False):
        return True

    RespCode = mod.RespCode
    CredInvalid = mod.CredentialInvalidError
    EndUser = mod.EndUser
    get_refresh_header = mod.get_refresh_header
    REFRESH_TOKEN_URL = mod.REFRESH_TOKEN_URL
    orig_request = EndApi.request

    async def fixed_refresh(self, cred: str, force: bool = False):
        """同一 cred 串行刷新；并发调用共享一次刷新结果"""
        if not cred:
            return None
        lock = _LOCKS.setdefault(cred, asyncio.Lock())
        async with lock:
            try:
                user = await EndUser.select_data_by_cred(cred, game_id=None)
            except Exception:
                user = None
            now = int(time.time())
            need_refresh = False
            if user and user.token:
                if user.last_cred_request_time:
                    if now - user.last_cred_request_time > 180:
                        need_refresh = True
                        logger.info("[ENDUID·API] Token 超过 3 分钟，需要刷新")
                    else:
                        logger.info(
                            f"[ENDUID·API] 使用缓存的 token（距上次请求 {now - user.last_cred_request_time} 秒）"
                        )
                else:
                    need_refresh = True
                if not need_refresh and not force:
                    return user.token
            else:
                need_refresh = True

            if not need_refresh and not force:
                return user.token if user else None

            headers = get_refresh_header(cred)
            session = await self.get_session()
            max_retries = 3
            retry_delay = 1.0
            for attempt in range(1, max_retries + 1):
                try:
                    proxy = self._get_proxy()
                    async with session.get(
                        REFRESH_TOKEN_URL, headers=headers, proxy=proxy
                    ) as resp:
                        if resp.content_type and "json" in resp.content_type:
                            res = await resp.json()
                        else:
                            text = await resp.text()
                            logger.error(
                                f"[ENDUID·API] Token 刷新失败: HTTP {resp.status}, body={text[:200]}"
                            )
                            if attempt < max_retries:
                                await asyncio.sleep(retry_delay)
                                continue
                            return None
                        code = res.get("code")
                        if code == RespCode.OK and res.get("message") == "OK":
                            token = res["data"]["token"]
                            await EndUser.update_data_by_xx(
                                {"cookie": cred},
                                token=token,
                                last_cred_request_time=now,
                            )
                            logger.info(
                                f"[ENDUID·API] Token 刷新成功 (timestamp={res.get('timestamp')})"
                            )
                            return token
                        if code in (
                            RespCode.CRED_INVALID,
                            RespCode.TOKEN_INVALID,
                            RespCode.LOGIN_EXPIRED,
                        ):
                            logger.warning(
                                f"[ENDUID·API] Token 刷新失败（凭证失效 code={code}）"
                            )
                            raise CredInvalid(f"凭证失效 code={code}")
                        logger.error(f"[ENDUID·API] Token 刷新失败: {res}")
                        if attempt < max_retries:
                            await asyncio.sleep(retry_delay)
                            continue
                        return None
                except CredInvalid:
                    raise
                except Exception as e:
                    if attempt < max_retries:
                        await asyncio.sleep(retry_delay)
                        continue
                    logger.error(f"[ENDUID·API] Token 刷新异常（已重试{max_retries}次）: {e}")
                    return None
            return None

    async def patched_request(self, *args, **kwargs):
        res = await orig_request(self, *args, **kwargs)
        try:
            if (
                isinstance(res, dict)
                and res.get("code") == RespCode.CRED_INVALID
                and res.get("message") == "登录过期，请重新登录"
            ):
                cred = kwargs.get("cred")
                if cred is None and len(args) >= 3:
                    cred = args[2]
                if cred:
                    logger.info(
                        "[ENDUID·API] 返回 401，可能 token 被并发刷新替换，强制刷新后重试"
                    )
                    try:
                        tok = await self.refresh_token(cred, force=True)
                    except CredInvalid:
                        return res
                    if tok:
                        res2 = await orig_request(self, *args, **kwargs)
                        if res2 is not None:
                            return res2
        except Exception as e:
            logger.debug(f"[XArknightsUID·enduid补丁] {e}")
        return res

    EndApi.refresh_token = fixed_refresh
    EndApi.request = patched_request
    EndApi._xark_token_patch = True
    logger.info("[XArknightsUID·补丁] 已为 EndUID 应用 token 刷新互斥 + 401 重试（运行时，不改文件）")
    return True


async def _watch():
    while True:
        try:
            apply_patch()
        except Exception as e:
            logger.debug(f"[XArknightsUID·enduid补丁] {e}")
        await asyncio.sleep(15)


def start_enduid_patch():
    try:
        apply_patch()
    except Exception as e:
        logger.debug(f"[XArknightsUID·enduid补丁] {e}")
    task = _STATE.get("task")
    if task is None or task.done():
        try:
            loop = asyncio.get_event_loop()
            _STATE["task"] = loop.create_task(_watch())
        except Exception:
            pass
