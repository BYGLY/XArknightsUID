"""XArknightsUID 自建账号存储（EndUID 未安装时的后端）

表：xarknights_user
  user_id / bot_id / uid / cred / token / skd_uid / updated
存放在 core 的 GsData.db 中，不与其他插件冲突。
"""
import sqlite3
import time


def _db():
    from gsuid_core.data_store import get_res_path

    return get_res_path() / "GsData.db"


def _conn():
    con = sqlite3.connect(_db(), timeout=10)
    con.execute("""CREATE TABLE IF NOT EXISTS xarknights_user (
        user_id TEXT, bot_id TEXT, uid TEXT PRIMARY KEY,
        cred TEXT, token TEXT, skd_uid TEXT, updated INTEGER)""")
    return con


def enduid_installed() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("gsuid_core.plugins.EndUID.EndUID.end_bind") is not None
    except Exception:
        return False


def backend() -> str:
    return "enduid" if enduid_installed() else "own"


def upsert(user_id: str, bot_id: str, uid: str, cred: str, token: str, skd_uid: str = ""):
    con = _conn()
    con.execute(
        "INSERT INTO xarknights_user(user_id,bot_id,uid,cred,token,skd_uid,updated) "
        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET "
        "user_id=excluded.user_id,bot_id=excluded.bot_id,cred=excluded.cred,"
        "token=excluded.token,skd_uid=excluded.skd_uid,updated=excluded.updated",
        (user_id, bot_id, uid, cred, token, skd_uid, int(time.time())),
    )
    con.commit()
    con.close()


def get_by_uid(uid: str) -> dict | None:
    try:
        con = _conn()
        row = con.execute(
            "SELECT user_id,bot_id,uid,cred,token,skd_uid FROM xarknights_user WHERE uid=?",
            (str(uid),),
        ).fetchone()
        con.close()
    except Exception:
        return None
    if not row:
        return None
    keys = ["user_id", "bot_id", "uid", "cred", "token", "skd_uid"]
    return dict(zip(keys, row))


def get_by_user(user_id: str, bot_id: str) -> dict | None:
    try:
        con = _conn()
        row = con.execute(
            "SELECT user_id,bot_id,uid,cred,token,skd_uid FROM xarknights_user "
            "WHERE user_id=? AND bot_id=? ORDER BY updated DESC LIMIT 1",
            (str(user_id), str(bot_id)),
        ).fetchone()
        con.close()
    except Exception:
        return None
    if not row:
        return None
    keys = ["user_id", "bot_id", "uid", "cred", "token", "skd_uid"]
    return dict(zip(keys, row))


def delete(user_id: str, bot_id: str) -> int:
    con = _conn()
    cur = con.execute(
        "DELETE FROM xarknights_user WHERE user_id=? AND bot_id=?",
        (str(user_id), str(bot_id)),
    )
    con.commit()
    n = cur.rowcount
    con.close()
    return n


# ---------------- 绑定（自建后端用，语义对齐 EndBind.ark_uid） ----------------
def _bind_conn():
    con = _conn()
    con.execute("""CREATE TABLE IF NOT EXISTS xark_bind (
        user_id TEXT, bot_id TEXT, ark_uid TEXT DEFAULT '', updated INTEGER,
        PRIMARY KEY(user_id, bot_id))""")
    return con


def bind_list(user_id: str, bot_id: str) -> list[str]:
    con = _bind_conn()
    row = con.execute(
        "SELECT ark_uid FROM xark_bind WHERE user_id=? AND bot_id=?",
        (str(user_id), str(bot_id)),
    ).fetchone()
    con.close()
    if not row or not row[0]:
        return []
    return [u for u in row[0].split("_") if u]


def bind_set(user_id: str, bot_id: str, uids: list[str]):
    con = _bind_conn()
    con.execute(
        "INSERT INTO xark_bind(user_id,bot_id,ark_uid,updated) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id,bot_id) DO UPDATE SET ark_uid=excluded.ark_uid,updated=excluded.updated",
        (str(user_id), str(bot_id), "_".join(uids), int(time.time())),
    )
    con.commit()
    con.close()


def bind_insert(user_id: str, bot_id: str, uid: str) -> int:
    uids = bind_list(user_id, bot_id)
    if uid in uids:
        return 0
    uids.append(uid)
    bind_set(user_id, bot_id, uids)
    return 1


def bind_remove(user_id: str, bot_id: str, uid: str) -> int:
    uids = bind_list(user_id, bot_id)
    if uid not in uids:
        return -1
    uids.remove(uid)
    bind_set(user_id, bot_id, uids)
    return 0
