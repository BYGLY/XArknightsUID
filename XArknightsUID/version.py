"""版本常量

游戏客户端 / 资源版本优先读服务器上实际同步到的 ``data/ArknightsUID/version.json``
（由 core 的版本检查写入），读不到才退回内置默认值——避免帮助页长期显示旧版本号。
"""
import json

from gsuid_core.logger import logger

XArknightsUID_version = "1.41.0"

_DEFAULT_CLIENT_VERSION = "2.7.71"
_DEFAULT_RES_VERSION = "26-09-22-07-47-20_6c71fa"


def _load_game_version() -> tuple[str, str]:
    try:
        from gsuid_core.data_store import get_res_path

        path = get_res_path() / "ArknightsUID" / "version.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            client = data.get("clientVersion") or _DEFAULT_CLIENT_VERSION
            res = data.get("resVersion") or _DEFAULT_RES_VERSION
            return client, res
    except Exception as e:
        logger.debug(f"[XArknightsUID] 读取 version.json 失败，使用内置版本号: {e}")
    return _DEFAULT_CLIENT_VERSION, _DEFAULT_RES_VERSION


Arknights_Client_version, Arknights_Res_version = _load_game_version()
