# src/psopt/solver/gurobi_adapter.py
"""
本模块提供 Gurobi 求解器的具体适配器实现。
基于 gurobipy 库。
"""

from typing import Any, Dict, Optional
from .base import BaseSolver

try:
    import gurobipy as gp
    from gurobipy import GRB
    GUROBI_AVAILABLE = True
except ImportError:
    GUROBI_AVAILABLE = False


class GurobiAdapter(BaseSolver):
    """Gurobi 求解器适配器。"""

    def __init__(self):
        if not GUROBI_AVAILABLE:
            raise ImportError("未安装 gurobipy，请先执行 `pip install gurobipy` 并在系统中配置 Gurobi 许可证。")
        
        # 初始化 Gurobi 环境与模型容器
        self.env = gp.Env(empty=True)
        self.env.setParam("OutputFlag", 0) # 默认关闭详细的求解日志，如有需要可开启
        self.env.start()
        self.model = gp.Model(env=self.env)


    def get_num_vars(self) -> int:
        """
        返回当前模型变量总数。

        Gurobi 惰性更新，查询属性前须先刷新，否则读到旧值。
        """
        self.model.update()
        return self.model.NumVars


    def write_lp(self, path: str) -> None:
        """
        将模型导出为 LP 文件（write 按扩展名识别格式，导出前自动刷新）。
        """
        self.model.write(path)


    def get_num_constrs(self) -> int:
        """
        返回当前模型约束总数（查询前先刷新）。
        """
        self.model.update()
        return self.model.NumConstrs


    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> Any:
        # 映射变量类型
        if vtype == 'C':
            g_type = GRB.CONTINUOUS
        elif vtype == 'B':
            g_type = GRB.BINARY
        elif vtype == 'I':
            g_type = GRB.INTEGER
        else:
            raise ValueError(f"未知的变量类型: {vtype}")
            
        # 调用 Gurobi 添加变量
        var = self.model.addVar(lb=lb, ub=ub, vtype=g_type, name=name)
        return var


    def add_constr(self, lhs: Any, sense: str, rhs: Any, name: str = "") -> Any:
        # 根据 sense 生成 Gurobi 的约束
        if sense == "<=":
            constr = self.model.addConstr(lhs <= rhs, name=name)
        elif sense == ">=":
            constr = self.model.addConstr(lhs >= rhs, name=name)
        elif sense == "==":
            constr = self.model.addConstr(lhs == rhs, name=name)
        else:
            raise ValueError(f"未知的约束符号: {sense}")
        return constr


    def set_objective(self, expr: Any, sense: str) -> None:
        if sense.lower() == "minimize":
            self.model.setObjective(expr, GRB.MINIMIZE)
        elif sense.lower() == "maximize":
            self.model.setObjective(expr, GRB.MAXIMIZE)
        else:
            raise ValueError(f"未知的优化方向: {sense}")


    def relax_integers(self) -> None:
        # 遍历模型中的所有变量，修改其 VType 属性为连续变量
        for v in self.model.getVars():
            if v.VType in (GRB.BINARY, GRB.INTEGER):
                v.VType = GRB.CONTINUOUS


    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        if options:
            for key, value in options.items():
                self.model.setParam(key, value)
                
        self.model.optimize()
        
        # 映射 Gurobi 状态码到通用字符串
        status_map = {
            GRB.OPTIMAL: "OPTIMAL",
            GRB.INFEASIBLE: "INFEASIBLE",
            GRB.INF_OR_UNBD: "INF_OR_UNBD",
            GRB.UNBOUNDED: "UNBOUNDED",
            GRB.TIME_LIMIT: "TIME_LIMIT"
        }
        return status_map.get(self.model.Status, "UNKNOWN")


    def get_value(self, var: Any) -> float:
        return var.X


    def set_bounds(self, var: Any, lb: float, ub: float) -> None:
        var.LB = lb
        var.UB = ub


    def set_vtype(self, var: Any, vtype: str) -> None:
        vtype_map = {'C': GRB.CONTINUOUS, 'B': GRB.BINARY, 'I': GRB.INTEGER}
        var.VType = vtype_map[vtype]
