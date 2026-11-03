# src/psopt/core/var.py
"""
本模块定义了决策变量类 (Var)。
Var 继承自 Expr，因为单个变量本身就是一个最简单的表达式。
这样设计使得变量可以直接参与四则运算。
"""

from typing import Any
from .expr import Expr

class Var(Expr):
    """决策变量类，继承自表达式类。lb/ub/vtype 仅作数据记录，供 unfix 恢复边界用。"""
    def __init__(
        self, 
        solver_object: Any, 
        name: str = "",
        lb: float = 0.0, 
        ub: float = float('inf'), 
        vtype: str = 'C'
    ):
        super().__init__(solver_object)
        self.name = name
        self.lb = lb
        self.ub = ub
        self.vtype = vtype

    def __repr__(self) -> str:
        return f"Var({self.name})"
