"""Read-only validation shared by direct setup and interrupted Nacos operations."""
import time


def probe(profile):
    """用独立连接只读检查候选库；不能初始化表、迁移数据或替换当前连接池。"""
    from app.bootstrap.database import GaussDB
    from scripts.init_database import validate
    began = time.monotonic()
    try:
        with GaussDB(config_override=profile, pooled=False) as db:
            validate(db)
    except Exception:
        # 驱动异常可能带连接串或密码，管理接口统一返回可操作且不含凭据的提示。
        raise ValueError('平台连接测试未通过：请检查地址、账号、驱动及目标库结构。不会自动建表或迁移数据。') from None
    return {'ready': True, 'elapsed_ms': round((time.monotonic()-began)*1000, 1)}
