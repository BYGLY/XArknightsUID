"""XArknightsUID 数据库模型

本插件复用 EndUID 的数据库（EndBind / EndUser），
与 EndUID 共享森空岛 Cred（登录凭证互通，永久同步）。

- EndBind.ark_uid   : 明日方舟 UID（多绑用 "_" 分隔）
- EndUser.game_id   : 1=明日方舟（ARKNIGHTS_GAME_ID）
- EndUser.cookie    : 森空岛 Cred
- EndUser.token     : Skland Token
- EndUser.skland_user_id : 森空岛用户 ID

推送配置独立存储于 XArknightsPush 表。
"""
from collections.abc import Sequence
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import Field

from gsuid_core.utils.database.base_models import (
    Push,
    T_BaseIDModel,
    with_session,
)
from gsuid_core.webconsole.mount_app import GsAdminModel, PageSchema, site

try:
    from gsuid_core.plugins.EndUID.EndUID.utils.constants import ARKNIGHTS_GAME_ID
    from gsuid_core.plugins.EndUID.EndUID.utils.database.models import (
        EndBind,
        EndUser,
    )
except ImportError as _e:
    raise ImportError(
        "[XArknightsUID] 无法导入 EndUID 数据库模型，"
        "请确认已安装 EndUID 插件（本插件与 EndUID 共享登录凭证数据库）。"
    ) from _e

# 字段名映射：XArknightsUID 旧字段 -> EndUser 字段
_ATTR_MAP = {
    "cred": "cookie",
    "cookie": "cookie",
    "token": "token",
    "skd_uid": "skland_user_id",
    "skland_user_id": "skland_user_id",
    "uid": "uid",
    "sign_switch": "sign_switch",
    "push_switch": "push_switch",
}




# ---- 用 EndUID 的 hg_token 现换 cred/token（避免 cookie 过期导致「用户未登录」） ----
_FRESH_AUTH: dict[str, tuple[float, str, str]] = {}


async def _fresh_auth_by_uid(uid: str) -> tuple[str, str] | None:
    """返回 (cred, token)；失败返回 None。结果缓存 5 分钟。"""
    import sqlite3
    import time as _t
    import json as _json

    hit = _FRESH_AUTH.get(str(uid))
    if hit and _t.time() - hit[0] < 300:
        return hit[1], hit[2]

    try:
        from gsuid_core.data_store import get_res_path

        db = get_res_path() / "GsData.db"
        con = sqlite3.connect(db)
        row = con.execute(
            "select hg_token from EndUser where uid=? and game_id=1 and hg_token is not null limit 1",
            (str(uid),),
        ).fetchone()
        if not row or not row[0]:
            con.close()
            return None
        hg = row[0]

        import aiohttp

        ua = "Skland/1.21.0 (com.hypergryph.skland; build:102100065; iOS 17.6.0) Alamofire/5.7.1"
        async with aiohttp.ClientSession() as sess:
            async with sess.post(
                "https://as.hypergryph.com/user/oauth2/v2/grant",
                json={"appCode": "4ca99fa6b56cc2ba", "token": hg, "type": 0},
                headers={"User-Agent": ua, "Content-Type": "application/json;charset=utf-8"},
            ) as r:
                g = await r.json()
            if g.get("status") != 0:
                con.close()
                return None
            async with sess.post(
                "https://zonai.skland.com/api/v1/user/auth/generate_cred_by_code",
                json={"kind": 1, "code": g["data"]["code"]},
                headers={"User-Agent": ua, "Content-Type": "application/json;charset=utf-8"},
            ) as r:
                c = await r.json()
            cred = (c.get("data") or {}).get("cred")
            if not cred:
                con.close()
                return None
            async with sess.get(
                "https://zonai.skland.com/api/v1/auth/refresh",
                headers={"cred": cred, "User-Agent": ua, "Content-Type": "application/json"},
            ) as r:
                t = await r.json()
            token = (t.get("data") or {}).get("token")
            if not token:
                con.close()
                return None

        con.execute(
            "update EndUser set cookie=?, token=?, last_cred_request_time=? "
            "where uid=? and game_id=1",
            (cred, token, int(_t.time()), str(uid)),
        )
        con.commit()
        con.close()
        _FRESH_AUTH[str(uid)] = (_t.time(), cred, token)
        return cred, token
    except Exception as e:
        logger.warning(f"[XArknightsUID] 刷新 cred 失败 {uid}: {e}")
        return None

class ArknightsBind:
    """适配层：复用 EndUID 的 EndBind 表（ark_uid 字段存方舟 UID）"""

    @classmethod
    async def get_uid_list_by_game(
        cls,
        user_id: str,
        bot_id: str,
        game_name: str | None = None,
    ) -> list[str] | None:
        from ..xark_db import backend as _backend, bind_list as _bind_list

        if _backend() == "own":
            uids = _bind_list(user_id, bot_id)
            return uids or None

        data = await EndBind.get_data_by_user_id(user_id, bot_id)
        if data is None or not data.ark_uid:
            return None
        return [u for u in data.ark_uid.split("_") if u]

    @classmethod
    async def get_uid_by_game(
        cls,
        user_id: str,
        bot_id: str,
        game_name: str | None = None,
    ) -> str | None:
        uid_list = await cls.get_uid_list_by_game(user_id, bot_id)
        if not uid_list:
            return None
        return uid_list[0]

    @classmethod
    async def insert_uid(
        cls,
        user_id: str,
        bot_id: str,
        uid: str,
        group_id: str | None = None,
        lenth_limit: int | None = None,
        is_digit: bool | None = True,
        game_name: str | None = None,
    ) -> int:
        from ..xark_db import backend as _backend, bind_insert as _bind_insert

        if _backend() == "own":
            return _bind_insert(user_id, bot_id, uid)

        return await EndBind.insert_ark_uid(
            user_id=user_id,
            bot_id=bot_id,
            uid=uid,
            group_id=group_id,
        )

    @classmethod
    async def switch_uid_by_game(
        cls,
        user_id: str,
        bot_id: str,
        uid: str | None = None,
        game_name: str | None = None,
    ) -> int:
        uid_list = await cls.get_uid_list_by_game(user_id, bot_id)
        if not uid_list:
            return -1
        if len(uid_list) <= 1:
            return -3

        from ..xark_db import backend as _backend, bind_set as _bind_set

        if _backend() == "own":
            if not uid:
                uid = uid_list[1]
            if uid not in uid_list:
                return -2
            uid_list.remove(uid)
            uid_list.insert(0, uid)
            _bind_set(user_id, bot_id, uid_list)
            return 0
        if uid is None or not uid:
            uid = uid_list[1]
            old_uid = uid_list[0]
            uid_list.remove(uid)
            uid_list.remove(old_uid)
            uid_list.insert(0, uid)
            uid_list.append(old_uid)
        elif uid not in uid_list:
            return -2
        else:
            uid_list.remove(uid)
            uid_list.insert(0, uid)
        await EndBind.update_data(user_id, bot_id, ark_uid="_".join(uid_list))
        return 0

    @classmethod
    async def delete_uid(
        cls,
        user_id: str,
        bot_id: str,
        uid: str,
        game_name: str | None = None,
    ) -> int:
        from ..xark_db import backend as _backend, bind_remove as _bind_remove

        if _backend() == "own":
            return _bind_remove(user_id, bot_id, uid)

        ok = await EndBind.remove_ark_uid(user_id, bot_id, uid)
        return 0 if ok else -1


class ArknightsUser:
    """适配层：复用 EndUID 的 EndUser 表（game_id=1 为明日方舟）"""

    @classmethod
    @with_session
    async def select_data_by_uid(
        cls,
        session: AsyncSession,
        uid: str,
        game_name: str | None = None,
    ):
        sql = select(EndUser).where(
            EndUser.uid == uid,
            EndUser.game_id == ARKNIGHTS_GAME_ID,
        )
        result = await session.execute(sql)
        data = result.scalars().all()
        return data[0] if data else None

    @classmethod
    async def get_user_attr_by_uid(
        cls,
        uid: str,
        attr: str,
        game_name: str | None = None,
    ):
        # EndUID 未安装时走自建表
        from ..xark_db import backend as _backend, get_by_uid as _own

        if _backend() == "own":
            row = _own(uid)
            if not row:
                return None
            return row.get(_ATTR_MAP.get(attr, attr))

        data = await cls.select_data_by_uid(uid, game_name)
        mapped = _ATTR_MAP.get(attr, attr)

        # cred / token 统一现换，避免库里的旧 cookie 过期导致「用户未登录」
        if attr in ("cred", "cookie", "token"):
            fresh = await _fresh_auth_by_uid(uid)
            if fresh:
                return fresh[0] if attr in ("cred", "cookie") else fresh[1]
        if data is None:
            return None
        return getattr(data, mapped, None)

    @classmethod
    async def select_data_by_cred(cls, cred: str):
        return await EndUser.select_data_by_cred(cred, game_id=ARKNIGHTS_GAME_ID)

    @classmethod
    async def get_token_by_cred(cls, cred: str) -> str | None:
        result = await cls.select_data_by_cred(cred)
        return getattr(result, "token") if result else None

    @classmethod
    async def get_uid_by_cred(cls, cred: str) -> str | None:
        result = await cls.select_data_by_cred(cred)
        return getattr(result, "uid") if result else None

    @classmethod
    async def insert_data(
        cls,
        user_id: str,
        bot_id: str,
        **data,
    ) -> int:
        mapped = {_ATTR_MAP.get(k, k): v for k, v in data.items()}
        mapped.setdefault("game_id", ARKNIGHTS_GAME_ID)
        return await EndUser.insert_data(user_id, bot_id, **mapped)

    @classmethod
    async def update_data(
        cls,
        user_id: str,
        bot_id: str,
        **data,
    ) -> int:
        mapped = {_ATTR_MAP.get(k, k): v for k, v in data.items()}
        mapped.setdefault("game_id", ARKNIGHTS_GAME_ID)
        uid = mapped.pop("uid", None)
        if uid is None:
            return await EndUser.update_data(user_id, bot_id, **mapped)
        return await EndUser.update_data_by_uid(uid, bot_id, **mapped)

    @classmethod
    async def update_user_attr_by_uid(
        cls,
        uid: str,
        attr: str,
        value: str,
    ) -> bool:
        mapped_attr = _ATTR_MAP.get(attr, attr)
        retcode = -1
        data = await cls.select_data_by_uid(uid)
        if data is not None:
            retcode = await EndUser.update_data_by_uid(
                uid,
                data.bot_id,
                **{mapped_attr: value},
            )
        return not bool(retcode)

    @classmethod
    async def update_user_data(cls, uid: str, data: dict | None = None):
        data = data or {}
        mapped = {_ATTR_MAP.get(k, k): v for k, v in data.items()}
        mapped.setdefault("game_id", ARKNIGHTS_GAME_ID)
        return await EndUser.update_data_by_uid(uid, None, **mapped)

    @classmethod
    @with_session
    async def get_all_user(
        cls,
        session: AsyncSession,
        without_error: bool = True,
    ) -> Sequence:
        sql = select(EndUser).where(
            EndUser.game_id == ARKNIGHTS_GAME_ID,
            EndUser.cookie.is_not(None),
            EndUser.cookie != "",
        )
        if without_error:
            sql = sql.where(EndUser.status.is_(None))
        result = await session.execute(sql)
        return result.scalars().all()

    @classmethod
    async def get_all_push_user_list(cls):
        users = await cls.get_all_user()
        return [u for u in users if u.push_switch != "off"]


class ArknightsPush(Push, table=True):
    __tablename__ = "XArknightsPush"
    __table_args__ = {"extend_existing": True}

    uid: str | None = Field(default=None, title="明日方舟UID")
    skd_uid: str | None = Field(default=None, title="森空岛用户ID")
    ap_push: bool | None = Field(default=False, title="理智推送")
    ap_value: int | None = Field(default=110, title="理智推送阈值")
    ap_is_push: bool | None = Field(default=False, title="理智是否已经推送")
    training_push: bool | None = Field(default=False, title="训练室推送")
    training_value: int | None = Field(default=30, title="训练室推送阈值")
    training_is_push: bool | None = Field(default=False, title="训练室是否已经推送")
    version_push: bool | None = Field(default=False, title="版本更新推送")
    version_is_push: bool | None = Field(default=False, title="版本更新是否已经推送")

    @classmethod
    async def insert_push_data(cls, bot_id: str, uid: str, skd_uid: str):
        await cls.full_insert_data(
            bot_id=bot_id,
            uid=uid,
            skd_uid=skd_uid,
            ap_push=True,
            ap_value=110,
            ap_is_push=False,
            training_push=True,
            training_value=140,
            training_is_push=False,
        )

    @classmethod
    @with_session
    async def base_select_data(
        cls,
        session: AsyncSession,
        **data,
    ) -> T_BaseIDModel | None:
        stmt = select(cls)
        for k, v in data.items():
            stmt = stmt.where(getattr(cls, k) == v)
        result = await session.execute(stmt)
        data = result.scalars().all()
        return data[0] if data else None

    @classmethod
    async def update_push_data(cls, uid: str, data: dict) -> bool:
        retcode = -1
        if await cls.data_exist(uid=uid):
            retcode = await cls.update_data_by_uid(
                uid,
                cls.bot_id,
                None,
                **data,
            )
        return not bool(retcode)

    @classmethod
    async def change_push_status(
        cls,
        mode: Literal["ap", "training"],
        uid: str,
        status: str,
    ):
        await cls.update_push_data(uid, {f"{mode}_is_push": status})

    @classmethod
    async def select_push_data(cls, uid: str) -> T_BaseIDModel | None:
        return await cls.base_select_data(uid=uid)

    @classmethod
    async def push_exists(cls, uid: str) -> bool:
        return await cls.data_exist(uid=uid)

    @classmethod
    @with_session
    async def delete_push_data_by_uid(
        cls,
        session: AsyncSession,
        uid: str,
    ) -> bool:
        """按 UID 删除推送配置"""
        stmt = select(cls).where(cls.uid == uid)
        result = await session.execute(stmt)
        data = result.scalars().all()
        if not data:
            return False
        for row in data:
            await session.delete(row)
        return True


@site.register_admin
class ArknightsPushadmin(GsAdminModel):
    pk_name = "id"
    page_schema = PageSchema(label="明日方舟推送管理", icon="fa fa-database")  # type: ignore

    # 配置管理模型
    model = ArknightsPush


class ArknightsJpBind(Push, table=True):
    """明日方舟日服（Yostar JP）绑定表：持久化 yostar_uid + yostar_token"""

    __tablename__ = "XArknightsJpBind"
    __table_args__ = {"extend_existing": True}

    user_id: str | None = Field(default=None, title="用户ID")
    uid: str | None = Field(default=None, title="游戏UID")
    yostar_uid: str | None = Field(default=None, title="Yostar账号ID")
    yostar_token: str | None = Field(default=None, title="Yostar Token")
    yssid: str | None = Field(default=None, title="Yostar网页Session YSSID")
    yssid_sig: str | None = Field(default=None, title="Yostar网页Session YSSID.sig")
    portal_email: str | None = Field(default=None, title="Yostar网页登录邮箱")
    nickname: str | None = Field(default=None, title="昵称")
    level: int | None = Field(default=None, title="等级")
    is_current: bool | None = Field(default=False, title="是否当前服务器")

    @classmethod
    @with_session
    async def get_data_by_user(
        cls,
        session: AsyncSession,
        user_id: str,
        bot_id: str,
    ):
        stmt = select(cls).where(
            cls.user_id == user_id,
            cls.bot_id == bot_id,
        )
        result = await session.execute(stmt)
        data = result.scalars().all()
        return data[0] if data else None

    @classmethod
    async def insert_data(
        cls,
        user_id: str,
        bot_id: str,
        **data,
    ) -> int:
        await cls.full_insert_data(
            user_id=user_id,
            bot_id=bot_id,
            **data,
        )
        return 0

    @classmethod
    @with_session
    async def update_data(
        cls,
        session: AsyncSession,
        user_id: str,
        bot_id: str,
        **data,
    ) -> bool:
        row = (
            await session.execute(
                select(cls).where(cls.user_id == user_id, cls.bot_id == bot_id)
            )
        ).scalars().first()
        if row is None:
            return False
        for k, v in data.items():
            setattr(row, k, v)
        await session.commit()
        return True

    @classmethod
    @with_session
    async def delete_by_user(
        cls,
        session: AsyncSession,
        user_id: str,
        bot_id: str,
    ) -> bool:
        row = (
            await session.execute(
                select(cls).where(cls.user_id == user_id, cls.bot_id == bot_id)
            )
        ).scalars().first()
        if row is None:
            return False
        await session.delete(row)
        await session.commit()
        return True

    @classmethod
    async def set_current(
        cls,
        user_id: str,
        bot_id: str,
        is_current: bool,
    ) -> bool:
        """设置日服是否为当前服务器"""
        row = await cls.get_data_by_user(user_id, bot_id)
        if row is None:
            return False
        return await cls.update_data(user_id, bot_id, is_current=is_current)

    @classmethod
    async def is_current_jp(
        cls,
        user_id: str,
        bot_id: str,
    ) -> bool:
        """当前 UID 是否为日服账号"""
        row = await cls.get_data_by_user(user_id, bot_id)
        return row is not None and bool(row.is_current)


@site.register_admin
class ArknightsJpBindAdmin(GsAdminModel):
    pk_name = "id"
    page_schema = PageSchema(label="日服绑定管理", icon="fa fa-users")  # type: ignore

    # 配置管理模型
    model = ArknightsJpBind
