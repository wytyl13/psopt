# src/psopt/core/expr.py
"""
本模块定义了代数表达式类 (Expr)。
通过重载 Python 的运算符（+, -, *, <=, >=, ==），将数学公式自然地翻译为底层求解器能理解的代数树。
"""

from typing import Any, Union

class Expr:
    """
    代数表达式包装类。
    内部持有底层求解器（如 Gurobi）的表达式对象（如 LinExpr, QuadExpr）。
    """
    def __init__(self, solver_object: Any):
        self._solver_object = solver_object

    def __add__(self, other: Union["Expr", float, int]) -> "Expr":
        # 如果加的是数字，直接与底层对象相加
        if isinstance(other, (int, float)):
            return Expr(self._solver_object + other)
        # 如果是 Expr，抽取其底层对象相加
        elif isinstance(other, Expr):
            return Expr(self._solver_object + other._solver_object)
        else:
            return NotImplemented

    def __radd__(self, other: Union[float, int]) -> "Expr":
        # 支持 5 + x 的情形
        return Expr(other + self._solver_object)

    def __sub__(self, other: Union["Expr", float, int]) -> "Expr":
        if isinstance(other, (int, float)):
            return Expr(self._solver_object - other)
        elif isinstance(other, Expr):
            return Expr(self._solver_object - other._solver_object)
        else:
            return NotImplemented

    def __rsub__(self, other: Union[float, int]) -> "Expr":
        # 支持 5 - x 的情形
        return Expr(other - self._solver_object)

    def __mul__(self, other: Union["Expr", float, int]) -> "Expr":
        # 在电力系统优化中，主要出现常数乘以变量，线性表达式乘以常数。
        # 不支持变量乘以变量（非线性）。
        if isinstance(other, (int, float)):
            return Expr(self._solver_object * other)
        elif isinstance(other, Expr):
            # Gurobi 等求解器原生支持线性/二次表达式相乘，这里直接透传
            return Expr(self._solver_object * other._solver_object)
        else:
            return NotImplemented

    def __rmul__(self, other: Union[float, int]) -> "Expr":
        return Expr(other * self._solver_object)

    def __truediv__(self, other: Union[float, int]) -> "Expr":
        if isinstance(other, (int, float)):
            return Expr(self._solver_object * (1.0 / other))
        else:
            return NotImplemented

    def __neg__(self) -> "Expr":
        return Expr(-self._solver_object)

    # 比较运算符返回 Constr 对象，不直接触发底层添加约束
    def __le__(self, other: Union["Expr", float, int]) -> "Constr":
        from .constr import Constr
        return Constr(self, "<=", other)

    def __ge__(self, other: Union["Expr", float, int]) -> "Constr":
        from .constr import Constr
        return Constr(self, ">=", other)

    def __eq__(self, other: Union["Expr", float, int]) -> "Constr":
        from .constr import Constr
        return Constr(self, "==", other)
