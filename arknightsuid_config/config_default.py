from gsuid_core.utils.plugins_config.models import (
    GSC,
    GsBoolConfig,
    GsIntConfig,
    GsListStrConfig,
    GsStrConfig,
)

CONIFG_DEFAULT: dict[str, GSC] = {
    "SignTime": GsListStrConfig("每晚签到时间设置", "每晚森空岛签到时间设置(时,分)", ["0", "38"]),
    "SignReportSimple": GsBoolConfig(
        "简洁签到报告",
        "开启后可以大大减少每日签到报告字数",
        True,
    ),
    "SchedSignin": GsBoolConfig(
        "定时签到",
        "开启后每晚按「每晚签到时间设置」自动执行签到任务",
        True,
    ),
    "CheckTime": GsListStrConfig("每晚检票时间设置", "每晚森空岛检票时间设置(时,分)", ["0", "40"]),
    "CheckReportSimple": GsBoolConfig(
        "简洁检票报告",
        "开启后可以大大减少每日检票报告字数",
        True,
    ),
    "SchedCheckin": GsBoolConfig(
        "定时检票",
        "开启后每晚按「每晚检票时间设置」自动执行检票任务",
        True,
    ),
    "CrazyNotice": GsBoolConfig(
        "催命模式",
        "开启后当达到推送阈值将会一直推送",
        False,
    ),
    "AnnMinuteCheck": GsIntConfig("公告推送时间检测（单位min）", "公告推送时间检测（单位min）", 1, 60),
}
