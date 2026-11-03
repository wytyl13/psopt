# src/psopt/solver/__init__.py
"""
多求解器适配层。
"""
from .base import BaseSolver
# 这里不自动导入 GurobiAdapter，避免未安装 gurobipy 时报错，
# 实际使用时由用户按需实例化。

__all__ = ["BaseSolver"]
