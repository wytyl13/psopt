#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/06 17:19
@Author  : niyilong and weiyutao
@File    : copt_adapter.py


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

    def __init__(self, mip_gap: Optional[float] = None, log_file: Optional[str] = None,
                 console_log: bool = True):
        """初始化 COPT 环境与模型容器。

        Args:
            mip_gap (Optional[float]): MIP 相对容差；None 用 COPT 默认。
            log_file (Optional[str]): 求解日志文件路径；None 关闭日志。

        Returns:
            None
        """
        super().__init__(mip_gap)
        if not COPT_AVAILABLE:
            raise ImportError(
                "未安装 coptpy，请先执行 `pip install coptpy` 并配置 COPT 许可证。"
            )
        # 创建环境与模型；日志文件用 Model.setLogFile（EnvrConfig.Set 不校验未知名、静默失效）
        self.env = cp.Envr()
        self.model = self.env.createModel("psopt")

        # 控制台日志：默认关闭，传入 log_file 时打开（终端+文件双写）。
        # COPT 的 Logging 同控终端与文件级别，console_log=False 无法只关终端——
        # 传 log_file 时始终 Logging=1 保证文件详细日志，终端随之输出
        if log_file:
            self.model.setLogFile(log_file)
        self.model.setParam(COPT.Param.Logging, 1 if log_file else 0)

        if self.mip_gap is not None:
            self.model.setParam(COPT.Param.RelGap, self.mip_gap)
    
    def set_param(self, key: str, value: Any) -> None:
        """设置 COPT 参数；Gurobi 风格参数名映射到 COPT 对应参数。

        COPT 的 Logging 同时控制终端与文件日志级别，无法像 Gurobi 那样
        只关终端保留文件——映射后两者一起静默。
        """
        if key == "LogToConsole":
            self.model.setParam(COPT.Param.Logging, value)
        else:
            self.model.setParam(key, value)

    def get_num_vars(self) -> int:
        """返回当前模型变量总数。

        Returns:
            int: 变量总数。
        """
        return self.model.cols

    def get_num_constrs(self) -> int:
        """返回当前模型约束总数。

        Returns:
            int: 约束总数。
        """
        return self.model.rows

    def write_lp(self, path: str) -> None:
        """将模型导出为 LP 文件（write 按扩展名识别格式）。

        Args:
            path (str): 输出文件路径（按扩展名识别格式）。

        Returns:
            None
        """
        self.model.write(path)

    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> Any:
        """添加单个变量，返回 COPT 原生 Var 对象。

        COPT 的 addVar 直接支持 lb/ub/vtype/name 参数。

        Args:
            name (str): 变量名称。
            lb (float): 变量下界。
            ub (float): 变量上界。
            vtype (str): 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)。

        Returns:
            Any: COPT 原生 Var 对象。
        """
        if vtype not in self._VTYPE_MAP:
            raise ValueError(f"未知的变量类型: {vtype}")
        var = self.model.addVar(
            lb=lb,
            ub=ub,
            vtype=self._VTYPE_MAP[vtype],
            name=name,
        )
        return var

    def add_constr(self, lhs: Any, sense: str, rhs: Any, name: str = "") -> Any:
        """添加线性约束。

        COPT 的 addConstr 支持直接传入表达式或使用 sense 常量，
        统一用 sense 字符串映射，保持与 Gurobi 适配器一致。

        Args:
            lhs (Any): 约束左侧的底层表达式对象。
            sense (str): 约束符号 ('<=', '>=', '==')。
            rhs (Any): 约束右侧的底层表达式对象。
            name (str): 约束名称（辅助调试）。

        Returns:
            Any: COPT 原生约束对象。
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
        """设置目标函数。

        Args:
            expr (Any): 底层表达式对象。
            sense (str): 优化方向 ('minimize' 或 'maximize')。

        Returns:
            None
        """
        if sense.lower() == "minimize":
            self.model.setObjective(expr, sense=COPT.MINIMIZE)
        elif sense.lower() == "maximize":
            self.model.setObjective(expr, sense=COPT.MAXIMIZE)
        else:
            raise ValueError(f"未知的优化方向: {sense}")

    def relax_integers(self) -> None:
        """将所有整数/二进制变量松弛为连续变量。

        COPT 没有直接的 relax 方法，遍历模型全部变量，修改 vtype 属性。

        Returns:
            None
        """
        for var in self.model.getVars():
            # COPT 的 vtype 属性返回 COPT.INTEGER / COPT.BINARY / COPT.CONTINUOUS
            if var.vtype in (COPT.INTEGER, COPT.BINARY):
                var.vtype = COPT.CONTINUOUS

    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        """执行求解。

        COPT 参数通过 setParam 设置，状态码通过 model.status 读取。

        Args:
            options (Optional[Dict[str, Any]]): 求解器参数选项，key 可传 COPT.Param.XXX。

        Returns:
            str: 求解状态字符串（'OPTIMAL' / 'INFEASIBLE' / 'INF_OR_UNBD' / 'UNBOUNDED' / 'TIME_LIMIT' / 'UNKNOWN'）。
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

        # COPT 状态码映射到通用字符串（COPT 到时限的状态常量名是 TIMEOUT，非 TIME_LIMIT）
        status_map = {
            COPT.OPTIMAL: "OPTIMAL",
            COPT.INFEASIBLE: "INFEASIBLE",
            COPT.INF_OR_UNB: "INF_OR_UNBD",
            COPT.UNBOUNDED: "UNBOUNDED",
            COPT.TIMEOUT: "TIME_LIMIT",
        }
        return status_map.get(self.model.status, "UNKNOWN")


    def get_value(self, var: Any) -> float:
        """获取变量在求解后的数值（COPT 的 Var 对象通过 .x 属性读取）。

        Args:
            var (Any): COPT 原生变量对象。

        Returns:
            float: 变量当前取值。
        """
        return var.x


    def get_objval(self) -> Optional[float]:
        """返回目标函数当前值。

        Returns:
            Optional[float]: 目标值；无可行解时属性不存在，返回 None。
        """
        try:
            return self.model.objval
        except AttributeError:
            return None


    def get_mip_gap(self) -> Optional[float]:
        """返回 MIP 相对 gap。

        coptpy 无现成 gap 属性，用 (objval − bestbnd) / |objval| 自算。

        Returns:
            Optional[float]: gap；无可行解或目标值为 0 无法除时 None。
        """
        try:
            obj, bnd = self.model.objval, self.model.bestbnd
        except AttributeError:
            return None
        if obj == 0:
            return None
        return (obj - bnd) / abs(obj)


    def set_bounds(self, var: Any, lb: float, ub: float) -> None:
        """修改变量上下界（用于固定/解除固定变量）。

        Args:
            var (Any): COPT 原生变量对象。
            lb (float): 新下界。
            ub (float): 新上界。

        Returns:
            None
        """
        var.lb = lb
        var.ub = ub


    def set_vtype(self, var: Any, vtype: str) -> None:
        """修改变量类型（用于五阶段策略中的松弛与恢复）。

        Args:
            var (Any): COPT 原生变量对象。
            vtype (str): 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)。

        Returns:
            None
        """
        var.vtype = self._VTYPE_MAP[vtype]
