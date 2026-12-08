#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:32
@Author  : niyilong and weiyutao
@File    : base.py

本模块定义了所有底层求解器适配器必须遵循的抽象基类 (BaseSolver)。
上层代数建模模块（core）仅依赖此基类提供的接口，不依赖任何具体的求解器 API。
"""


from abc import ABC, abstractmethod
from typing import Any, Dict, Optional
import numpy as np

class BaseSolver(ABC):
    """求解器适配器抽象基类。

    负责将上层的代数对象翻译为具体求解器的原生对象（变量、表达式、约束），并执行求解。
    """

    def __init__(self, mip_gap: Optional[float] = None):
        """初始化适配器。

        Args:
            mip_gap (Optional[float]): MIP 相对容差；None 用求解器默认。

        Returns:
            None
        """
        self.mip_gap = mip_gap
        

    @abstractmethod
    def get_num_vars(self) -> int:
        """[抽象方法] 返回当前模型变量总数。

        Returns:
            int: 变量总数。
        """
        pass
    
    
    @abstractmethod
    def write_lp(self, path: str) -> None:
        """[抽象方法] 将模型导出为 LP 文件。

        Args:
            path (str): 输出文件路径（按扩展名识别格式）。

        Returns:
            None
        """
        pass

    @abstractmethod
    def get_num_constrs(self) -> int:
        """[抽象方法] 返回当前模型约束总数。

        Returns:
            int: 约束总数。
        """
        pass


    @abstractmethod
    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> Any:
        """[抽象方法] 添加变量。

        Args:
            name (str): 变量名称。
            lb (float): 变量下界。
            ub (float): 变量上界。
            vtype (str): 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)。

        Returns:
            Any: 底层求解器的原生变量对象。
        """
        pass

    @abstractmethod
    def add_constr(self, lhs: Any, sense: str, rhs: Any, name: str = "") -> Any:
        """[抽象方法] 添加约束。

        Args:
            lhs (Any): 约束左侧的底层表达式对象。
            sense (str): 约束符号 ('<=', '>=', '==')。
            rhs (Any): 约束右侧的底层表达式对象。
            name (str): 约束名称（辅助调试）。

        Returns:
            Any: 底层求解器的原生约束对象。
        """
        pass

    @abstractmethod
    def set_objective(self, expr: Any, sense: str) -> None:
        """[抽象方法] 设置目标函数。

        Args:
            expr (Any): 底层表达式对象。
            sense (str): 优化方向 ('minimize' 或 'maximize')。

        Returns:
            None
        """
        pass

    @abstractmethod
    def relax_integers(self) -> None:
        """[抽象方法] 将模型中所有二进制/整数变量松弛为连续变量。

        用于 5 阶段求解策略的阶段 1（LP 体检）和阶段 3（固定启停后的 LP 求解）。

        Returns:
            None
        """
        pass

    @abstractmethod
    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        """[抽象方法] 执行求解。

        Args:
            options (Optional[Dict[str, Any]]): 求解器参数选项（如时间限制、MIPGap 等）。

        Returns:
            str: 求解状态字符串（如 'OPTIMAL', 'INFEASIBLE', 'TIME_LIMIT'）。
        """
        pass

    @abstractmethod
    def set_param(self, key: str, value: Any) -> None:
        """[抽象方法] 设置求解器参数（求解前后均可调用，如 LogToConsole、TimeLimit）。

        Args:
            key (str): 参数名，按各求解器原生命名传递。
            value (Any): 参数值。

        Returns:
            None
        """
        pass

    @abstractmethod
    def get_objval(self) -> Optional[float]:
        """[抽象方法] 返回目标函数当前值（需在 solve 之后调用）。

        Returns:
            Optional[float]: 目标值；无可行解时 None。
        """
        pass

    @abstractmethod
    def get_mip_gap(self) -> Optional[float]:
        """[抽象方法] 返回 MIP 相对 gap。

        Returns:
            Optional[float]: gap；LP 求解或无可行解时 None。
        """
        pass

    @abstractmethod
    def get_value(self, var: Any) -> float:
        """[抽象方法] 获取底层变量在求解后的数值。

        Args:
            var (Any): 底层求解器的原生变量对象。

        Returns:
            float: 变量当前取值。
        """
        pass

    @abstractmethod
    def set_bounds(self, var: Any, lb: float, ub: float) -> None:
        """[抽象方法] 修改变量上下界（用于固定/解除固定变量）。

        Args:
            var (Any): 底层求解器的原生变量对象。
            lb (float): 新下界。
            ub (float): 新上界。

        Returns:
            None
        """
        pass

    @abstractmethod
    def set_vtype(self, var: Any, vtype: str) -> None:
        """[抽象方法] 修改变量类型（用于五阶段策略中的松弛与恢复）。

        Args:
            var (Any): 底层求解器的原生变量对象。
            vtype (str): 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)。

        Returns:
            None
        """
        pass

    # ── 截断窗口求解模式专用接口（非抽象：新后端须补齐本节方法）──

    def get_matrix(self) -> Dict[str, Any]:
        """导出求解矩阵 A/rhs/sense/lb/ub/vtype/obj/obj_offset/var_names（列序=addVar 顺序）。

        Returns:
            Dict[str, Any]: 求解矩阵各分量（详见 GurobiAdapter.get_matrix）。
        """
        raise NotImplementedError(f"{type(self).__name__} 未实现 get_matrix")

    def get_solution(self) -> np.ndarray:
        """批量取当前解向量（与 get_matrix 列序对齐）。

        Returns:
            np.ndarray: (n,) 全部变量取值。
        """
        raise NotImplementedError(f"{type(self).__name__} 未实现 get_solution")

    def set_bounds_bulk(self, vars: list, lbs: list, ubs: list) -> None:
        """批量修改变量上下界。

        Args:
            vars (list): 底层求解器原生变量对象列表。
            lbs (list): 新下界列表（与 vars 等长）。
            ubs (list): 新上界列表（与 vars 等长）。

        Returns:
            None
        """
        raise NotImplementedError(f"{type(self).__name__} 未实现 set_bounds_bulk")

    def set_vtype_bulk(self, vars: list, vtypes: list) -> None:
        """批量修改变量类型。

        Args:
            vars (list): 底层求解器原生变量对象列表。
            vtypes (list): 类型列表 'C'/'B'/'I'（与 vars 等长）。

        Returns:
            None
        """
        raise NotImplementedError(f"{type(self).__name__} 未实现 set_vtype_bulk")

    def solve_submatrix(self, sub: Dict[str, Any], budget: float, gap: float, tag: str,
                        bin_path: Optional[str] = None):
        """从矩阵视图新建底层子模型并求解（截断窗口的窗口子模型）。

        预算单位按求解器而定（Gurobi=work 单位，COPT=秒），同一数值直接传递。

        Args:
            sub (Dict[str, Any]): 截断子模型各分量（A/rhs/sense/obj/lb/ub/vt/start）。
            budget (float): 求解预算（超时即停）。
            gap (float): 窗口子模型允许的 MIPGap。
            tag (str): 模型名（日志定位用）。
            bin_path (Optional[str]): 子模型 COPT bin 的保存路径（求解前写出，同名覆盖）；
                仅 COPT 后端实现，其他后端忽略；None 不保存。

        Returns:
            tuple: (自由列取值 ndarray 或 None, mipgap 或 None, 状态字符串)。
        """
        raise NotImplementedError(f"{type(self).__name__} 未实现 solve_submatrix")

    def get_work(self) -> float:
        """返回上次 solve 的求解代价（Gurobi=work 单位，COPT=秒），供预算自适应。

        Returns:
            float: 求解代价。
        """
        raise NotImplementedError(f"{type(self).__name__} 未实现 get_work")

    def has_solution(self) -> bool:
        """当前模型是否持有可行解（超时/中断后判断有无 incumbent）。

        Returns:
            bool: 有解 True。
        """
        raise NotImplementedError(f"{type(self).__name__} 未实现 has_solution")
