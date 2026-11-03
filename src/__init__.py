# src/psopt/__init__.py
"""
psopt: 电力系统生产模拟优化包。
核心模块包括 core(建模代数层), solver(求解器适配层), data(数据校验层), models(物理模型层) 等。
"""

__version__ = "1.0.0"

# 暴露最核心的建模容器和数据类型，方便外部直接 import psopt
from .core.model import Model
from .core.env import Env
from .data.contract import SystemData
from .data.validator import DataValidator

__all__ = [
    "Model",
    "Env",
    "SystemData",
    "DataValidator"
]
