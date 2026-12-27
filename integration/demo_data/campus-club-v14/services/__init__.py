"""services 包初始化。

本文件不做任何运行时导入，避免包初始化阶段形成循环依赖。
各服务模块（auth_service、activity_service、registration_service、
roster_service、admin_service）可直接按模块路径导入。
"""

__all__ = [
    "auth_service",
    "activity_service",
    "registration_service",
    "roster_service",
    "admin_service",
]
