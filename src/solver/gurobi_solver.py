#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:32
@Author  : niyilong and weiyutao
@File    : gurobi_solver.py

本模块提供 Gurobi 求解器的具体适配器实现。
基于 gurobipy 库。
"""


from typing import Any, Dict, List, Optional
import os
import numpy as np
import scipy.sparse as sp
from .base import BaseSolver
from ..config import SOLVER_THREADS

try:
    import gurobipy as gp
    from gurobipy import GRB
    GUROBI_AVAILABLE = True
except ImportError:
    GUROBI_AVAILABLE = False


class GurobiAdapter(BaseSolver):
    """Gurobi 求解器适配器。"""

    def __init__(self, mip_gap: Optional[float] = None, log_file: Optional[str] = None,
                 console_log: bool = True, threads: Optional[int] = None):
        """初始化 Gurobi 环境与模型容器。

        Args:
            mip_gap (Optional[float]): MIP 相对容差；None 用 Gurobi 默认。
            log_file (Optional[str]): 求解日志文件路径；None 关闭日志。
            threads (Optional[int]): 求解线程数；None 用 src/config.py 的 SOLVER_THREADS。
                在 env 级设置，主模型的每次求解（任何时域长度）都用它；截断子模型见 self.threads。

        Returns:
            None
        """
        super().__init__(mip_gap)
        if not GUROBI_AVAILABLE:
            raise ImportError("未安装 gurobipy，请先执行 `pip install gurobipy` 并在系统中配置 Gurobi 许可证。")

        # 初始化 Gurobi 环境与模型容器；日志参数全部在 env.start() 前设置——
        # 该阶段 setParam 不产生终端回显（model 级设置回显与否与时机有关，不可靠）
        self.env = gp.Env(empty=True)
        if log_file:
            self.env.setParam("LogFile", log_file)
            if not console_log:
                self.env.setParam("LogToConsole", 0)
            self.env.setParam("OutputFlag", 1)
        else:
            self.env.setParam("OutputFlag", 0)  # 默认关闭详细的求解日志
        if self.mip_gap is not None:
            self.env.setParam("MIPGap", self.mip_gap)
        # 2026-12-23 全阶段统一线程数（原：≥4320h 的主模型在入口写死 8，小算例和窗口子模型用全部核）
        self.threads: int = SOLVER_THREADS if threads is None else int(threads)
        self.env.setParam("Threads", self.threads)
        self.env.start()
        self.model = gp.Model(env=self.env)


    def set_param(self, key: str, value: Any) -> None:
        """设置 Gurobi 参数（如 LogToConsole、TimeLimit、MIPGap）。"""
        self.model.setParam(key, value)


    def get_param(self, key: str) -> Any:
        """读取主模型当前 Gurobi 参数值（阶段间临时改参数后恢复用）。"""
        self.model.update()  # 模型级参数 setParam 后要先刷新才能读到新值
        return getattr(self.model.Params, key)


    def get_num_vars(self) -> int:
        """返回当前模型变量总数。

        Gurobi 惰性更新，查询属性前须先刷新，否则读到旧值。

        Returns:
            int: 变量总数。
        """
        self.model.update()
        return self.model.NumVars


    def write_lp(self, path: str) -> None:
        """将模型导出为 LP 文件（write 按扩展名识别格式，导出前自动刷新）。

        Args:
            path (str): 输出文件路径（按扩展名识别格式）。

        Returns:
            None
        """
        self.model.write(path)


    def get_num_constrs(self) -> int:
        """返回当前模型约束总数（查询前先刷新）。

        Returns:
            int: 约束总数。
        """
        self.model.update()
        return self.model.NumConstrs


    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> Any:
        """添加单个变量，返回 Gurobi 原生 Var 对象。

        Args:
            name (str): 变量名称。
            lb (float): 变量下界。
            ub (float): 变量上界。
            vtype (str): 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)。

        Returns:
            Any: Gurobi 原生 Var 对象。
        """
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
        """添加线性约束（按 sense 生成 Gurobi 的比较表达式）。

        Args:
            lhs (Any): 约束左侧的底层表达式对象。
            sense (str): 约束符号 ('<=', '>=', '==')。
            rhs (Any): 约束右侧的底层表达式对象。
            name (str): 约束名称（辅助调试）。

        Returns:
            Any: Gurobi 原生约束对象。
        """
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
        """设置目标函数。

        Args:
            expr (Any): 底层表达式对象。
            sense (str): 优化方向 ('minimize' 或 'maximize')。

        Returns:
            None
        """
        if sense.lower() == "minimize":
            self.model.setObjective(expr, GRB.MINIMIZE)
        elif sense.lower() == "maximize":
            self.model.setObjective(expr, GRB.MAXIMIZE)
        else:
            raise ValueError(f"未知的优化方向: {sense}")


    def relax_integers(self) -> None:
        """将所有整数/二进制变量松弛为连续变量。

        遍历模型中的所有变量，修改其 VType 属性为连续变量。

        Returns:
            None
        """
        # 惰性更新下 getVars() 须先 update 才返回新加变量，否则空列表静默漏松弛
        self.model.update()
        # 遍历模型中的所有变量，修改其 VType 属性为连续变量
        for v in self.model.getVars():
            if v.VType in (GRB.BINARY, GRB.INTEGER):
                v.VType = GRB.CONTINUOUS


    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        """执行求解。

        Gurobi 参数通过 setParam 设置，状态码通过 model.Status 读取。

        Args:
            options (Optional[Dict[str, Any]]): 求解器参数选项（如 TimeLimit、MIPGap）。

        Returns:
            str: 求解状态字符串（'OPTIMAL' / 'INFEASIBLE' / 'INF_OR_UNBD' / 'UNBOUNDED' / 'TIME_LIMIT' / 'UNKNOWN'）。
        """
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
        """获取变量在求解后的数值（Gurobi 的 Var 对象通过 .X 属性读取）。

        Args:
            var (Any): Gurobi 原生变量对象。

        Returns:
            float: 变量当前取值。
        """
        return var.X


    def get_objval(self) -> Optional[float]:
        """返回目标函数当前值。

        无可行解（如 INFEASIBLE / TIME_LIMIT 未出解）时属性不存在，返回 None。

        Returns:
            Optional[float]: 目标值；无可行解时 None。
        """
        try:
            return self.model.ObjVal
        except (AttributeError, gp.GurobiError):
            return None


    def get_mip_gap(self) -> Optional[float]:
        """返回 MIP 相对 gap。

        LP 求解无此属性（Gurobi 抛 AttributeError），返回 None。

        Returns:
            Optional[float]: gap；LP 求解或无可行解时 None。
        """
        try:
            return self.model.MIPGap
        except (AttributeError, gp.GurobiError):
            return None


    def set_bounds(self, var: Any, lb: float, ub: float) -> None:
        """修改变量上下界（用于固定/解除固定变量）。

        Args:
            var (Any): Gurobi 原生变量对象。
            lb (float): 新下界。
            ub (float): 新上界。

        Returns:
            None
        """
        var.LB = lb
        var.UB = ub


    def set_vtype(self, var: Any, vtype: str) -> None:
        """修改变量类型（用于五阶段策略中的松弛与恢复）。

        Args:
            var (Any): Gurobi 原生变量对象。
            vtype (str): 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)。

        Returns:
            None
        """
        vtype_map = {'C': GRB.CONTINUOUS, 'B': GRB.BINARY, 'I': GRB.INTEGER}
        var.VType = vtype_map[vtype]


    def get_matrix(self) -> Dict[str, Any]:
        """导出求解矩阵（截断窗口求解模式的操作对象）。

        列序 = addVar 调用顺序（与 Model.add_var 登记顺序一致）；行序 = addConstr 顺序。
        Gurobi 的 Sense/VType 属性本就返回 '<'/'>'/'=' 与 'C'/'B'/'I' 字符，直接对齐本项目口径。

        Args: 无

        Returns:
            Dict[str, Any]: {"A": scipy.sparse.csr_matrix (m×n 约束系数),
                             "rhs": np.ndarray (m,), "sense": np.ndarray (m,) '<'/'>'/'=',
                             "lb"/"ub": np.ndarray (n,), "vtype": np.ndarray (n,) 'C'/'B'/'I',
                             "obj": np.ndarray (n,), "obj_offset": float 目标常数项（FOM/折算类，在 ObjCon 不在 obj 向量）,
                             "var_names": List[str] (n,) 列序变量全名}
        """
        self.model.update()
        vars = self.model.getVars()
        constrs = self.model.getConstrs()
        return {
            "A": sp.csr_matrix(self.model.getA()),
            "rhs": np.array([c.RHS for c in constrs]),
            "sense": np.array([c.Sense for c in constrs]),
            "lb": np.array([v.LB for v in vars]),
            "ub": np.array([v.UB for v in vars]),
            "vtype": np.array([v.VType for v in vars]),
            "obj": np.array([v.Obj for v in vars]),
            "obj_offset": self.model.ObjCon,
            "var_names": [v.VarName for v in vars],
        }


    def get_solution(self) -> np.ndarray:
        """批量取当前解向量（与 get_matrix 的列序对齐；需在 solve 出解后调用）。

        Args: 无

        Returns:
            np.ndarray: (n,) 全部变量取值。
        """
        return np.array(self.model.getAttr("X", self.model.getVars()))


    def set_bounds_bulk(self, vars: List[Any], lbs: List[float], ubs: List[float]) -> None:
        """批量修改变量上下界（用于按整解向量固定全部整数列）。

        Args:
            vars (List[Any]): Gurobi 原生变量对象列表。
            lbs (List[float]): 新下界列表（与 vars 等长）。
            ubs (List[float]): 新上界列表（与 vars 等长）。

        Returns:
            None
        """
        self.model.setAttr("LB", vars, list(lbs))
        self.model.setAttr("UB", vars, list(ubs))


    def set_vtype_bulk(self, vars: List[Any], vtypes: List[str]) -> None:
        """批量修改变量类型（用于整列松弛/恢复整数性）。

        Args:
            vars (List[Any]): Gurobi 原生变量对象列表。
            vtypes (List[str]): 类型列表 'C'/'B'/'I'（与 vars 等长）。

        Returns:
            None
        """
        self.model.setAttr("VType", vars, list(vtypes))


    def solve_submatrix(self, sub: Dict[str, Any], budget: float, gap: float, tag: str,
                        bin_path: Optional[str] = None, options: Optional[Dict[str, Any]] = None):
        """建 gurobipy 子模型并求解（参数照 MATLAB quickParams L1691-1693）。

        Args:
            sub (Dict[str, Any]): 截断子模型各分量（A/rhs/sense/obj/lb/ub/vt/start）。
            budget (float): WorkLimit 预算（work 单位）。
            gap (float): 窗口子模型允许的 MIPGap。
            tag (str): 模型名（日志定位用）。
            bin_path (Optional[str]): 子模型 COPT bin 的保存路径；仅 COPT 后端实现，本后端忽略。
            options (Optional[Dict[str, Any]]): 追加设置的 Gurobi 参数（在下面固定参数之后设）；
                阶段 1 松弛 LP 用它指定 Method=2、Crossover=0。

        Method 默认 1（对偶单纯形，同 MATLAB quickParams 的 Method=1；2026-12-23 定）：
        窗口、切负荷修复、备用修正的子模型都用它，原设置是 Gurobi 自动（-1）。

        Returns:
            tuple: (自由列取值 ndarray 或 None, mipgap 或 None, 状态字符串)。
        """
        m = gp.Model(f"trunc_{tag}")
        m.setParam("OutputFlag", 0)
        # 线程数与主模型统一（2026-11-23 的 OOM 教训仍适用：线程越多 MIP 内存越大，全周期回退子模型 ~559 万行）
        m.setParam("Threads", int(self.threads))  # 与主模型同线程数（2026-12-23 统一；原按子模型规模取 8 或全核）
        m.setParam("WorkLimit", float(budget))
        m.setParam("MIPGap", gap)
        m.setParam("MIPFocus", 1)
        m.setParam("Heuristics", 0.2)
        m.setParam("DualReductions", 0)
        opts = {"Method": 1}
        opts.update(options or {})
        for k, v in opts.items():
            m.setParam(k, v)
        y = m.addMVar(int(sub["lb"].size), lb=sub["lb"], ub=sub["ub"])
        int_cols = np.isin(sub["vt"], ["B", "I"])
        if int_cols.any():
            m.setAttr("VType", y[int_cols].tolist(), ["B"] * int(int_cols.sum()))
        m.setObjective(sub["obj"] @ y, GRB.MINIMIZE)
        m.addMConstr(sub["A"], y, sub["sense"], sub["rhs"])
        y.Start = sub["start"]
        m.optimize()
        print(f"[trunc-gurobi] {tag}: 停止原因={'预算用完' if m.Status == GRB.WORK_LIMIT else 'gap到' if m.Status == GRB.OPTIMAL else m.Status}，"
              f"工作量 {m.Work:.1f}/{float(budget):.1f}，{m.Runtime:.1f}s", flush=True)
        self.last_sub_work = float(m.Work)  # 子模型工作量（work 单位）；主模型的在 get_work()
        status = {GRB.OPTIMAL: "OPTIMAL", GRB.INFEASIBLE: "INFEASIBLE",
                  GRB.INF_OR_UNBD: "INF_OR_UNBD", GRB.TIME_LIMIT: "TIME_LIMIT"}.get(m.Status, "UNKNOWN")
        if m.SolCount == 0:
            return None, None, f"{status}/WORK_LIMIT"
        gap = None
        try:
            gap = float(m.MIPGap)
        except (AttributeError, gp.GurobiError):
            pass
        return np.array(y.X), gap, status


    def get_work(self) -> float:
        """返回上次 optimize 的 Gurobi 工作量（work 单位），供预算自适应。

        Returns:
            float: 工作量。
        """
        return float(self.model.Work)


    def has_solution(self) -> bool:
        """当前模型是否持有可行解（超时/中断后判断有无 incumbent）。

        Returns:
            bool: SolCount > 0。
        """
        return self.model.SolCount > 0
