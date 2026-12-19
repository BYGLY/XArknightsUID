from gsuid_core.sv import Plugins

Plugins(name="XArknightsUID", force_prefix=["ark", "mrfz"], allow_empty_prefix=False)

try:
    from .utils.enduid_patch import start_enduid_patch

    start_enduid_patch()
except Exception:
    pass
