# src/psopt/solver/cplex_adapter.py
"""
CPLEX 求解器适配器。
使用字符串字面量 'C'/'B'/'I' 指定变量类型，避免模块级属性访问错误。
"""

from typing import Any, Dict, Optional
from .base import BaseSolver

try:
    import cplex
    from cplex.exceptions import CplexError
    CPLEX_AVAILABLE = True
except ImportError:
    CPLEX_AVAILABLE = False


class CplexAdapter(BaseSolver):
    """CPLEX 求解器适配器。"""

    # 使用字符串字面量，CPLEX variables.add() 直接支持
    _VTYPE_MAP = {
        "C": "C",   # 连续
        "B": "B",   # 二进制
        "I": "I",   # 整数
    }

    def __init__(self):
        if not CPLEX_AVAILABLE:
            raise ImportError("未安装 cplex，请先执行 `pip install cplex` 并配置许可证。")
        self.model = cplex.Cplex()
        self.model.set_log_stream(None)      # 关闭详细日志（可选）
        self.model.set_error_stream(None)
        self.model.set_warning_stream(None)
        self.model.set_results_stream(None)

    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> Any:
        """添加单个变量。"""
        cplex_type = self._VTYPE_MAP.get(vtype, "C")
        idx = self.model.variables.add(
            names=[name],
            lb=[lb],
            ub=[ub],
            types=[cplex_type]
        )
        # CPLEX 返回的是索引序列，取第一个
        return idx[0]

    def add_constr(self, lhs: Any, sense: str, rhs: Any, name: str = "") -> Any:
        """添加线性约束。CPLEX 需要将表达式转为 (indices, coefficients) 形式。"""
        # 此处需要根据你的 Expr 底层对象实现进行适配
        # CPLEX 原生 API 使用 linear_constraints.add()
        # 如果 lhs/rhs 是 CPLEX 原生表达式对象，按以下方式处理：
        # 假设 lhs 是 (indices, vals) 的 SparsePair，或可转换为此形式
        raise NotImplementedError(
            "CPLEX 适配器的 add_constr 需要根据 Expr 底层对象的实际结构实现。"
            "建议先确认 core 层传给 solver 的 lhs/rhs 是 CPLEX 原生的 SparsePair 还是其他格式。"
        )

    def set_objective(self, expr: Any, sense: str) -> None:
        """设置目标函数。"""
        if sense.lower() == "minimize":
            self.model.objective.set_sense(self.model.objective.sense.minimize)
        else:
            self.model.objective.set_sense(self.model.objective.sense.maximize)
        # 此处需要将 expr 转为 CPLEX 的 objective.set_linear() 或 set_quadratic() 调用
        raise NotImplementedError("CPLEX 适配器的 set_objective 需要根据 Expr 底层对象实现。")

    def relax_integers(self) -> None:
        """将所有整数/二进制变量松弛为连续变量。"""
        # CPLEX 中通过 set_types 批量修改
        n = self.model.variables.get_num()
        types = self.model.variables.get_types()
        new_types = []
        for t in types:
            if t in ("B", "I"):
                new_types.append("C")
            else:
                new_types.append(t)
        if new_types != types:
            self.model.variables.set_types(range(n), new_types)

    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        """求解。"""
        if options:
            for key, value in options.items():
                try:
                    self.model.parameters.set(key, value)
                except CplexError:
                    pass
        self.model.solve()
        # CPLEX 状态码映射
        status = self.model.solution.get_status_string()
        if "optimal" in status.lower():
            return "OPTIMAL"
        elif "infeasible" in status.lower():
            return "INFEASIBLE"
        elif "unbounded" in status.lower():
            return "UNBOUNDED"
        else:
            return status

    def get_value(self, var: Any) -> float:
        """获取变量值。var 是 CPLEX 返回的索引。"""
        return self.model.solution.get_values(var)

    def set_bounds(self, var: Any, lb: float, ub: float) -> None:
        """修改变量上下界。var 是变量索引。"""
        self.model.variables.set_lower_bounds(var, lb)
        self.model.variables.set_upper_bounds(var, ub)

    def set_vtype(self, var: Any, vtype: str) -> None:
        """修改变量类型。var 是变量索引。"""
        self.model.variables.set_types(var, self._VTYPE_MAP[vtype])
