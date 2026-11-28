import hashlib
import hmac
import json
import time
from copy import deepcopy
from typing import Any, Literal, cast
from urllib.parse import urlparse

import msgspec
from aiohttp import ClientSession, ContentTypeError, TCPConnector
from gsuid_core.logger import logger
from gsuid_core.utils.plugins_config.gs_config import core_plugins_config

async def get_d_id() -> str:
    """惰性导入 crypto（cryptography / httpx 很重，推迟到真正需要设备指纹时再加载）"""
    from ...crypto import get_d_id as _impl

    return await _impl()
from ...database.models import ArknightsUser
from ...models.skland.models import (
    ArknightsAttendanceCalendarModel,
    ArknightsAttendanceModel,
    ArknightsPlayerInfoModel,
    ArknightsUserMeModel,
)
from .api import (
    ARK_API_USER,
    ARK_BINDING,
    ARK_PLAYER_INFO,
    ARK_REFRESH_TOKEN,
    ARK_SKD_CHECKIN,
    ARK_SKD_CHECKIN_INFO,
    ARK_SKD_SIGN,
)

proxy_url = core_plugins_config.get_config("proxy").data
ssl_verify = core_plugins_config.get_config("MhySSLVerify").data

# dId = get_d_id()

# async def get_header():
#     header = deepcopy(_HEADER)
#     header["dId"] = await get_d_id()
#     return header

_HEADER: dict[str, str] = {
    "User-Agent": "Skland/1.28.0 (com.hypergryph.skland; build:102800063; Android 35; ) Okhttp/4.11.0",
    "Accept-Encoding": "gzip",
    "Connection": "close",
    "Origin": "https://www.skland.com",
    "Referer": "https://www.skland.com/",
    "Content-Type": "application/json",
    "manufacturer": "Xiaomi",
    "os": "35",
    "dId": "",  # "de9759a5afaa634f",
}


header_for_sign = {
    "platform": "1",
    "timestamp": "",
    "dId": "",
    "vName": "1.28.0",
}


def generate_signature(token: str, path: str, body_or_query: str, dId: str = "") -> tuple[str, dict[str, str]]:
    t = str(int(time.time()) - 2)
    _token = token.encode("utf-8")
    header_ca = header_for_sign.copy()
    header_ca["timestamp"] = t
    header_ca["dId"] = dId
    header_ca_str = json.dumps(header_ca, separators=(",", ":"))
    s = path + body_or_query + t + header_ca_str
    hex_s = hmac.new(_token, s.encode("utf-8"), hashlib.sha256).hexdigest()
    md5 = hashlib.md5(hex_s.encode("utf-8")).hexdigest()
    return md5, header_ca


def get_sign_header(
    token: str,
    url: str,
    method: str,
    body: dict[Any, Any] | None,
    old_header: dict[str, str],
):
    h = old_header.copy()
    p = urlparse(url)
    if method.lower() == "get":
        h["sign"], header_ca = generate_signature(token, p.path, p.query)
    else:
        h["sign"], header_ca = generate_signature(token, p.path, json.dumps(body))
    h.update(header_ca)
    return h


class TokenExpiredError(Exception):
    pass




def _enduser_auth(uid: str):
    """本插件未存 cred 时，回退读取 EndUID 的绑定（hg_token → cred/token）"""
    import json as _json
    import sqlite3 as _sqlite3

    try:
        from gsuid_core.data_store import get_res_path

        db = get_res_path() / "GsData.db"
        con = _sqlite3.connect(db)
        row = con.execute(
            "select hg_token, skland_user_id from EndUser where uid=? and hg_token is not null "
            "order by last_cred_request_time desc limit 1", (str(uid),),
        ).fetchone()
        con.close()
    except Exception as e:
        logger.warning(f"[XArknightsUID] 读取 EndUID 绑定失败: {e}")
        return None
    if not row or not row[0]:
        return None
    return {"hg_token": row[0], "skd_uid": row[1]}


async def _auth_from_enduser(uid: str):
    info = _enduser_auth(uid)
    if not info:
        return None
    import json as _json
    from aiohttp import ClientSession

    ua = "Skland/1.21.0 (com.hypergryph.skland; build:102100065; iOS 17.6.0) Alamofire/5.7.1"
    async with ClientSession() as s:
        async with s.post(
            "https://as.hypergryph.com/user/oauth2/v2/grant",
            json={"appCode": "4ca99fa6b56cc2ba", "token": info["hg_token"], "type": 0},
            headers={"User-Agent": ua, "Content-Type": "application/json;charset=utf-8"},
        ) as r:
            g = await r.json()
        if g.get("status") != 0:
            return None
        async with s.post(
            "https://zonai.skland.com/api/v1/user/auth/generate_cred_by_code",
            json={"kind": 1, "code": g["data"]["code"]},
            headers={"User-Agent": ua, "Content-Type": "application/json;charset=utf-8"},
        ) as r:
            c = await r.json()
        cred = (c.get("data") or {}).get("cred")
        if not cred:
            return None
        async with s.get(
            "https://zonai.skland.com/api/v1/auth/refresh",
            headers={"cred": cred, "User-Agent": ua, "Content-Type": "application/json"},
        ) as r:
            t = await r.json()
        token = (t.get("data") or {}).get("token")
        if not token:
            return None
    return cred, token, str(info["skd_uid"] or "")

class TokenRefreshFailed(Exception):
    pass


class BaseArkApi:
    proxy_url: str | None = proxy_url if proxy_url else None

    async def _pass(
        self,
        gt: str,
        ch: str,
    ) -> tuple[str | None, str | None]:
        _pass_api = core_plugins_config.get_config("_pass_API").data
        if _pass_api:
            data = await self._ark_request(
                url=f"{_pass_api}&gt={gt}&challenge={ch}",
                method="GET",
            )
            if isinstance(data, int) or not data:
                return None, None
            else:
                validate = data["data"]["validate"]
                ch = data["data"]["challenge"]
        else:
            validate = None

        return validate, ch

    async def get_game_player_info(
        self,
        uid: str,
    ) -> int | ArknightsPlayerInfoModel:
        cred: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="cred",
        )
        token: str | None = None
        skd_uid: str | None = None
        if cred is None:
            fb = await _auth_from_enduser(uid)
            if fb:
                cred, token, skd_uid = fb
                logger.info("[XArknightsUID] 使用 EndUID 绑定完成鉴权")
        if cred is None:
            logger.info(f"cred is None {uid}")
            return -60
        if token is None:
            token = await ArknightsUser.get_user_attr_by_uid(uid=uid, attr="token")
        if token is None:
            logger.info(f"token is None {uid}")
            return -60
        is_vaild = await self.check_cred_valid(cred=cred, token=token)
        logger.info(f"is_vaild {is_vaild}")
        # if isinstance(is_vaild, bool):
        #     # await ArknightsUser.delete_user_data_by_uid(uid)
        #     return -61
        if not skd_uid:
            skd_uid = await ArknightsUser.get_user_attr_by_uid(uid=uid, attr="skd_uid")
        if skd_uid is None:
            return -60
        headers = deepcopy(_HEADER)
        headers["cred"] = cred
        headers["dId"] = await get_d_id()
        url = ARK_PLAYER_INFO + f"?uid={uid}&userId={skd_uid}"
        header = get_sign_header(token, url, "get", None, headers)
        raw_data = await self.ark_request(
            url=url,
            header=header,
        )
        logger.info(raw_data)
        if isinstance(raw_data, int):
            return raw_data
        if raw_data is None:
            return -61
        unpack_data = self.unpack(raw_data)
        if isinstance(unpack_data, int):
            return unpack_data
        else:
            return msgspec.convert(unpack_data, type=ArknightsPlayerInfoModel)

    async def skd_sign(self, uid: str) -> int | ArknightsAttendanceModel:
        cred: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="cred",
        )
        if cred is None:
            return -60
        token: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="token",
        )
        if token is None:
            return -60
        # is_vaild = await self.check_cred_valid(cred)
        # if isinstance(is_vaild, bool):
        #     await ArknightsUser.delete_user_data_by_uid(uid)
        #     return -61
        headers = deepcopy(_HEADER)
        headers["cred"] = cred
        # headers["dId"] = await get_d_id()
        data = {"uid": uid, "gameId": 1}
        # header = get_sign_header(token, ARK_SKD_SIGN, "post", data, headers)
        async with ClientSession(
            connector=TCPConnector(),
        ) as client:
            sign_response = await client.post(
                ARK_SKD_SIGN,
                headers=get_sign_header(token, ARK_SKD_SIGN, "post", data, headers),
                json=data,
            )
            sign_response_json = await sign_response.json()
        unpack_data = self.unpack(sign_response_json)
        if isinstance(unpack_data, int):
            return unpack_data
        else:
            logger.info(unpack_data)
            return msgspec.convert(unpack_data, ArknightsAttendanceModel)

    async def get_sign_info(
        self,
        uid: str,
    ) -> int | ArknightsAttendanceCalendarModel:
        cred: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="cred",
        )
        if cred is None:
            return -60
        token: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="token",
        )
        if token is None:
            return -60
        headers = deepcopy(_HEADER)
        headers["cred"] = cred
        headers["dId"] = await get_d_id()
        url = ARK_SKD_SIGN + f"?uid={uid}&gameId=1"
        header = get_sign_header(token, url, "get", None, headers)
        raw_data = await self.ark_request(
            url=url,
            method="GET",
            header=header,
        )
        if isinstance(raw_data, int):
            return raw_data
        if raw_data is None:
            return -61
        unpack_data = self.unpack(raw_data)
        if isinstance(unpack_data, int):
            return unpack_data
        else:
            logger.info(unpack_data)
            return msgspec.convert(unpack_data, ArknightsAttendanceCalendarModel)

    async def skd_checkin(self, uid: str) -> int | dict:
        """森空岛登岛检票（明日方舟版区每日任务，版区经验+5）

        按森空岛账号维度执行（无需游戏 uid 参数），gameId=1 为明日方舟。
        重复检票时返回 10001。
        """
        cred: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="cred",
        )
        if cred is None:
            return -60
        token: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="token",
        )
        if token is None:
            return -60
        headers = deepcopy(_HEADER)
        headers["cred"] = cred
        data = {"gameId": "1"}
        raw_data = await self.ark_request(
            url=ARK_SKD_CHECKIN,
            method="POST",
            header=get_sign_header(token, ARK_SKD_CHECKIN, "post", data, headers),
            data=data,
        )
        if isinstance(raw_data, int):
            return raw_data
        unpack_data = self.unpack(raw_data)
        logger.info(f"[ARK检票] {uid} 检票返回: {unpack_data}")
        return unpack_data if isinstance(unpack_data, dict) else {}

    async def get_checkin_info(self, uid: str) -> int | dict:
        """查询森空岛检票状态，返回 {"list": [{"gameId": 1, "checked": 0/1}]}"""
        cred: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="cred",
        )
        if cred is None:
            return -60
        token: str | None = await ArknightsUser.get_user_attr_by_uid(
            uid=uid,
            attr="token",
        )
        if token is None:
            return -60
        headers = deepcopy(_HEADER)
        headers["cred"] = cred
        headers["dId"] = await get_d_id()
        header = get_sign_header(token, ARK_SKD_CHECKIN_INFO, "get", None, headers)
        raw_data = await self.ark_request(
            url=ARK_SKD_CHECKIN_INFO,
            method="GET",
            header=header,
        )
        if isinstance(raw_data, int):
            return raw_data
        unpack_data = self.unpack(raw_data)
        logger.info(f"[ARK检票] {uid} 检票状态: {unpack_data}")
        return unpack_data if isinstance(unpack_data, dict) else {}

    async def check_cred_valid(
        self,
        cred: str | None = None,
        token: str | None = None,
        uid: str | None = None,
    ) -> bool | ArknightsUserMeModel:
        if uid is not None:
            cred = (
                cred
                if cred
                else await ArknightsUser.get_user_attr_by_uid(
                    uid=uid,
                    attr="cred",
                )
            )
            token = (
                token
                if token
                else await ArknightsUser.get_user_attr_by_uid(
                    uid=uid,
                    attr="token",
                )
            )
        if cred is None:
            return False
        if token is None:
            return False
        logger.info(f"check_cred_valid cred {cred} token {token}")
        header = deepcopy(_HEADER)
        header["cred"] = cred
        header["dId"] = await get_d_id()
        header = get_sign_header(token, ARK_API_USER, "get", None, header)
        raw_data = await self.ark_request(ARK_API_USER, header=header)
        logger.info(f"check_cred_valid {raw_data}")
        if isinstance(raw_data, int) or not raw_data:
            return False
        if "code" in raw_data and raw_data["code"] == 10001:
            logger.info(f"cred is invalid {raw_data}")
            return False
        unpack_data = self.unpack(raw_data)
        return msgspec.convert(unpack_data, type=ArknightsUserMeModel)

    def unpack(self, raw_data: dict) -> dict:
        # 网络失败/解析失败时 raw_data 可能为 None，防护避免 TypeError（定时任务 00:40 崩溃根因）
        if not isinstance(raw_data, dict):
            return {}
        try:
            data = raw_data["data"]
            return data if isinstance(data, dict) else {}
        except KeyError:
            return raw_data

    async def refresh_token(self, cred: str, uid: str | None = None) -> str:
        header = deepcopy(_HEADER)
        header["cred"] = cred
        header["sign_enable"] = "false"
        # header["dId"] = await get_d_id()
        raw_data = await self.ark_request(url=ARK_REFRESH_TOKEN, header=header)
        if isinstance(raw_data, int) or not raw_data:
            raise TokenRefreshFailed
        else:
            token = cast(str, self.unpack(raw_data)["token"])
            uid = await ArknightsUser.get_uid_by_cred(cred)
            if uid is not None:
                _ = await ArknightsUser.update_user_attr_by_uid(
                    uid=uid,
                    attr="token",
                    value=token,
                )
            return token

    async def get_binding_channel(self, cred: str, token: str) -> str:
        """获取明日方舟绑定渠道（官服 / B服），失败返回 ''"""
        try:
            headers = deepcopy(_HEADER)
            headers["cred"] = cred
            headers["dId"] = await get_d_id()
            header = get_sign_header(token, ARK_BINDING, "get", None, headers)
            raw_data = await self.ark_request(url=ARK_BINDING, header=header)
            if isinstance(raw_data, int) or not raw_data:
                return ""
            data = raw_data.get("data") or {}
            for item in data.get("list") or []:
                if item.get("appCode") != "arknights":
                    continue
                binds = item.get("bindingList") or []
                if not binds:
                    continue
                ch = (binds[0] or {}).get("channelName") or ""
                if "bilibili" in ch.lower() or "B服" in ch or "b服" in ch:
                    return "B服"
                if ch:
                    return "官服"
            return ""
        except Exception as e:
            logger.warning(f"[XArknightsUID] 获取绑定渠道失败: {e}")
            return ""

    async def ark_request(
        self,
        url: str,
        method: Literal["GET", "POST"] = "GET",
        header: dict[str, Any] = _HEADER,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        use_proxy: bool | None = False,
    ) -> dict | int | None:
        logger.debug(f"ark_request {url} {method} {header} {params} {data} {use_proxy}")
        try:
            raw_data = await self._ark_request(
                url=url,
                method=method,
                header=header,
                params=params,
                data=data,
                use_proxy=use_proxy,
            )
        except TokenExpiredError:
            new_token = await self.refresh_token(header["cred"])
            headers = deepcopy(header)
            headers["cred"] = header["cred"]
            headers["dId"] = await get_d_id()
            headers = get_sign_header(new_token, url, method, data, headers)
            raw_data = await self._ark_request(
                url=url,
                method=method,
                header=headers,
                params=params,
                data=data,
                use_proxy=use_proxy,
            )
        return raw_data

    async def _ark_request(
        self,
        url: str,
        method: Literal["GET", "POST"] = "GET",
        header: dict[str, Any] = _HEADER,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        use_proxy: bool | None = False,
    ) -> dict | int | None:
        async with ClientSession(
            connector=TCPConnector(verify_ssl=ssl_verify),
        ) as client:
            raw_data = {}
            if "cred" not in header:
                return 10001

            async with client.request(
                method=method,
                url=url,
                headers=header,
                params=params,
                json=data,
                proxy=self.proxy_url if use_proxy else None,
                timeout=300,
            ) as resp:
                try:
                    raw_data = await resp.json()
                except ContentTypeError:
                    _raw_data = await resp.text()
                    raw_data = {"code": -999, "data": _raw_data}
                logger.info(raw_data)

                # 判断code
                if raw_data["code"] == 0:
                    return raw_data

                if raw_data["code"] == 10000:
                    # 请求异常
                    logger.info(f"{url} {raw_data}")
                    raise TokenExpiredError

                if raw_data["code"] == 10001:
                    # 重复签到
                    return raw_data["code"]
