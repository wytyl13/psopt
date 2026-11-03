# src/psopt/core/constr.py
"""
本模块定义约束类 (Constr)。
当表达式之间发生比较运算（如 P <= P_max）时，会生成一个 Constr 对象。
该对象仅作为数据载体，只有被添加到 Model 中时，才会真正下发给求解器。
"""

from typing import Union
from .expr import Expr

class Constr:
    """代数约束容器类。"""
    
    def __init__(self, lhs: Expr, sense: str, rhs: Union[Expr, float, int]):
        self.lhs = lhs
        self.sense = sense
        
        # 将右侧的标量统一包装为 Expr，方便底层处理
        if isinstance(rhs, (int, float)):
            self.rhs = Expr(rhs)
        else:
            self.rhs = rhs

    def __repr__(self) -> str:
        return f"Constr({self.lhs} {self.sense} {self.rhs})"
