# src/psopt/solver/copt_adapter.py
"""
COPT 求解器适配器。
基于 coptpy 库，API 设计与 Gurobi 高度相似。
"""

from typing import Any, Dict, Optional
from .base import BaseSolver

try:
    import coptpy as cp
    from coptpy import COPT
    COPT_AVAILABLE = True
except ImportError:
    COPT_AVAILABLE = False


class CoptAdapter(BaseSolver):
    """COPT 求解器适配器。"""

    # 变量类型映射：core 层字符串 → COPT 常量
    _VTYPE_MAP = {
        "C": COPT.CONTINUOUS if COPT_AVAILABLE else None,
        "B": COPT.BINARY if COPT_AVAILABLE else None,
        "I": COPT.INTEGER if COPT_AVAILABLE else None,
    }

    def __init__(self):
        if not COPT_AVAILABLE:
            raise ImportError(
                "未安装 coptpy，请先执行 `pip install coptpy` 并配置 COPT 许可证。"
            )

        # 创建环境与模型
        self.env = cp.Envr()
        self.model = self.env.createModel("psopt")

        # 关闭详细日志（如需调试可改为 1）
        self.model.setParam(COPT.Param.Logging, 0)

    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> Any:
        """
        添加单个变量。
        COPT 的 addVar 支持 lb/ub/vtype/name 参数，直接返回 Var 对象。
        """
        copt_type = self._VTYPE_MAP.get(vtype, COPT.CONTINUOUS)
        var = self.model.addVar(
            lb=lb,
            ub=ub,
            vtype=copt_type,
            name=name,
        )
        return var

    def add_constr(self, lhs: Any, sense: str, rhs: Any, name: str = "") -> Any:
        """
        添加线性约束。
        COPT 的 addConstr 支持直接传入表达式或使用 sense 常量，
        这里统一用 sense 字符串映射，保持与 Gurobi 适配器一致。
        """
        sense_map = {
            "<=": COPT.LESS_EQUAL,
            ">=": COPT.GREATER_EQUAL,
            "==": COPT.EQUAL,
        }
        copt_sense = sense_map.get(sense)
        if copt_sense is None:
            raise ValueError(f"未知的约束符号: {sense}")

        constr = self.model.addConstr(lhs, copt_sense, rhs, name=name)
        return constr

    def set_objective(self, expr: Any, sense: str) -> None:
        """设置目标函数。"""
        if sense.lower() == "minimize":
            self.model.setObjective(expr, sense=COPT.MINIMIZE)
        elif sense.lower() == "maximize":
            self.model.setObjective(expr, sense=COPT.MAXIMIZE)
        else:
            raise ValueError(f"未知的优化方向: {sense}")

    def relax_integers(self) -> None:
        """
        将所有整数/二进制变量松弛为连续变量。
        COPT 没有直接的 relax 方法，遍历模型全部变量，修改 vtype 属性。
        """
        for var in self.model.getVars():
            # COPT 的 vtype 属性返回 COPT.INTEGER / COPT.BINARY / COPT.CONTINUOUS
            if var.vtype in (COPT.INTEGER, COPT.BINARY):
                var.vtype = COPT.CONTINUOUS

    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        """
        执行求解。
        COPT 参数通过 setParam 设置，状态码通过 model.status 读取。
        """
        if options:
            for key, value in options.items():
                try:
                    # 支持传入 COPT.Param.XXX 作为 key
                    self.model.setParam(key, value)
                except Exception:
                    # 忽略无法识别的参数，避免因版本差异导致崩溃
                    pass

        self.model.solve()

        # COPT 状态码映射到通用字符串
        status_map = {
            COPT.OPTIMAL: "OPTIMAL",
            COPT.INFEASIBLE: "INFEASIBLE",
            COPT.INF_OR_UNB: "INF_OR_UNBD",
            COPT.UNBOUNDED: "UNBOUNDED",
            COPT.TIME_LIMIT: "TIME_LIMIT",
        }
        return status_map.get(self.model.status, "UNKNOWN")

    def get_value(self, var: Any) -> float:
        """
        获取变量在求解后的数值。
        COPT 的 Var 对象通过 .x 或 .X 属性读取当前解。
        """
        return var.x

    def set_bounds(self, var: Any, lb: float, ub: float) -> None:
        """修改变量上下界。"""
        var.lb = lb
        var.ub = ub

    def set_vtype(self, var: Any, vtype: str) -> None:
        """修改变量类型。"""
        var.vtype = self._VTYPE_MAP[vtype]
