import asyncio
import threading

from gsuid_core.logger import logger


async def all_start():
    try:
        # 本插件复用 EndUID 数据库（EndBind/EndUser），无需数据迁移。
        logger.info("[XArknightsUID] 数据库复用 EndUID，跳过迁移")
    except Exception as e:
        logger.exception(e)


threading.Thread(target=lambda: asyncio.run(all_start()), daemon=True).start()
