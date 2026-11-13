#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/03 09:59
@Author  : niyilong and weiyutao
@File    : model.py

上层构建物理约束的入口，负责将 Var, Expr, Constr 翻译为底层求解器 API 调用。
"""

from typing import Dict, Optional, List, Union
from .env import Env
from .var import Var
from .expr import Expr
from .constr import Constr
from ..solver.base import BaseSolver


# ─────────────────────────────────────────────────────────────────────────────
# 模型总控容器
# ─────────────────────────────────────────────────────────────────────────────

class Model:
    """模型总控容器类。"""

    def __init__(self, solver: BaseSolver, env: Optional[Env] = None) -> None:
        """初始化模型容器。

        Args:
            solver (BaseSolver): 底层求解器适配器实例（如 GurobiAdapter）。
            env (Optional[Env]): 建模环境上下文，缺省时新建。

        Returns:
            None
        """
        self.solver: BaseSolver = solver
        self.env = env or Env()
        
        self._vars: Dict[str, Union[Var, Dict[tuple, Var]]] = {} # 登记所有建出来的变量
        self._constrs: List[Constr] = [] # 登记所有加进来的约束
        self._binary_var_names: List[str] = [] # 登记所有二进制变量名称


    def add_var(
        self, 
        name: str, 
        index_set: Optional[list] = None, 
        lb: float = 0.0, 
        ub: float = float('inf'), 
        vtype: str = 'C'
    ) -> Union[Var, Dict[tuple, Var]]:
        """添加变量，支持标量与多维索引。

        给定 index_set 时自动生成字典化变量群（如 [(uid, t), ...]）。

        Args:
            name (str): 变量基础名称。
            index_set (Optional[list]): 索引集合，不提供则创建标量变量。
            lb (float): 下界。
            ub (float): 上界。
            vtype (str): 类型 ('C', 'B', 'I')。

        Returns:
            Union[Var, Dict[tuple, Var]]: 标量返回 Var，索引返回 {索引元组: Var}。
        """
        
        # 二进制变量组登记（标量/索引统一在此判断一次）
        if vtype == 'B' and name not in self._binary_var_names:
            self._binary_var_names.append(name)

        if index_set is None:
            # 标量变量
            s_obj = self.solver.add_var(name, lb, ub, vtype)
            var = Var(s_obj, name, lb=lb, ub=ub, vtype=vtype)
            self._vars[name] = var
            return var
        else:
            # 多维索引变量
            var_dict = {}
            for idx in index_set:
                # 如果 idx 不是元组，统一转为元组
                idx_tuple = idx if isinstance(idx, tuple) else (idx,)
                
                # 拼接底层名称，如 P_th_海口_1_0
                idx_str = "_".join(str(i) for i in idx_tuple)
                full_name = f"{name}_{idx_str}"
                
                s_obj = self.solver.add_var(full_name, lb, ub, vtype)
                var_dict[idx_tuple] = Var(s_obj, full_name, lb=lb, ub=ub, vtype=vtype)
            
            # 同名多次调用（如多分区/多企业重复构建）时合并，避免相互覆盖
            if name in self._vars and isinstance(self._vars[name], dict):
                self._vars[name].update(var_dict)
            else:
                self._vars[name] = var_dict
            return var_dict


    def add_constr(self, constr: Constr, name: str = "") -> None:
        """添加约束到模型。

        Args:
            constr (Constr): 由代数运算生成的 Constr 对象。
            name (str): 约束名称（辅助调试）。

        Returns:
            None
        """
        # 提取底层的求解器对象
        lhs_solver = constr.lhs._solver_object
        rhs_solver = constr.rhs._solver_object
        
        self.solver.add_constr(lhs_solver, constr.sense, rhs_solver, name)
        # self._constrs.append(constr)  # 2026-11-13 注释：全库无读取方（计数走 num_constrs/求解器），520 万条 Constr+Expr 壳驻留约 GB 级；恢复登记时取消注释


    def set_objective(self, expr: Expr, sense: str = "minimize") -> None:
        """设置目标函数。

        Args:
            expr (Expr): 目标表达式。
            sense (str): 优化方向（'minimize' / 'maximize'）。

        Returns:
            None
        """
        self.solver.set_objective(expr._solver_object, sense)


    def solve(self, options: Optional[dict] = None) -> str:
        """执行求解。

        Args:
            options (Optional[dict]): 求解器参数（如 TimeLimit、MIPGap），不传用默认值。

        Returns:
            str: 求解状态（'OPTIMAL' / 'INFEASIBLE' / 'TIME_LIMIT' 等）。
        """
        return self.solver.solve(options)


    def set_param(self, key: str, value) -> None:
        """设置求解器参数（如 LogToConsole、TimeLimit），转发给适配器。

        Args:
            key (str): 参数名，按各求解器原生命名传递。
            value: 参数值。

        Returns:
            None
        """
        self.solver.set_param(key, value)


    def relax_integers(self) -> None:
        """松弛模型中的所有整数变量为连续变量。

        Returns:
            None
        """
        self.solver.relax_integers()


    def get_var(self, name: str) -> Union[Var, Dict[tuple, Var]]:
        """根据名称获取已注册的变量对象。

        Args:
            name (str): 变量组名称。

        Returns:
            Union[Var, Dict[tuple, Var]]: 标量返回 Var，索引返回 {索引元组: Var}。
        """
        if name not in self._vars:
            raise KeyError(f"模型中不存在名为 {name} 的变量组")
        return self._vars[name]


    def get_value(self, var: Var) -> float:
        """获取变量的求解结果（需在 solve 之后调用）。

        Args:
            var (Var): 目标变量。

        Returns:
            float: 变量当前取值。
        """
        return self.solver.get_value(var._solver_object)


    def get_objval(self) -> Optional[float]:
        """获取目标函数当前值（需在 solve 之后调用，转求解器）。

        Returns:
            Optional[float]: 目标值；无可行解时 None。
        """
        return self.solver.get_objval()


    def get_mip_gap(self) -> Optional[float]:
        """获取 MIP 相对 gap（转求解器）。

        Returns:
            Optional[float]: gap；LP 求解或无可行解时 None。
        """
        return self.solver.get_mip_gap()


    def fix(self, var: Var, value: float) -> None:
        """固定变量取值（上下界同设为 value）。

        Args:
            var (Var): 目标变量。
            value (float): 固定值。

        Returns:
            None
        """
        self.solver.set_bounds(var._solver_object, value, value)


    def unfix(self, var: Var) -> None:
        """解除固定，恢复变量创建时的原始上下界。

        Args:
            var (Var): 目标变量。

        Returns:
            None
        """
        self.solver.set_bounds(var._solver_object, var.lb, var.ub)


    def set_vtype(self, var: Var, vtype: str) -> None:
        """修改变量类型。

        Args:
            var (Var): 目标变量。
            vtype (str): 新类型（'C', 'B', 'I'）。

        Returns:
            None
        """
        self.solver.set_vtype(var._solver_object, vtype)


    def get_binary_var_names(self) -> List[str]:
        """返回所有按 vtype='B' 创建的变量组名。

        Returns:
            List[str]: 二进制变量组名列表。
        """
        return self._binary_var_names
    
    
    @property
    def num_vars(self) -> int:
        """当前模型变量总数（转求解器）。"""
        return self.solver.get_num_vars()
    
    
    @property
    def num_constrs(self) -> int:
        """当前模型约束总数（转求解器）。"""
        return self.solver.get_num_constrs()


    # ── 截断窗口求解模式专用接口（转发求解器，详见 BaseSolver 同名方法）──

    def get_matrix(self) -> Dict[str, object]:
        """导出求解矩阵 A/rhs/sense/lb/ub/vtype/obj/obj_offset/var_names。

        列序 = add_var 调用顺序，约束行序 = add_constr 顺序；截断子模型据此构造。

        Args: 无

        Returns:
            Dict[str, object]: 求解矩阵各分量（详见 BaseSolver.get_matrix）。
        """
        return self.solver.get_matrix()


    def get_solution(self) -> list:
        """批量取当前解向量（与 get_matrix 列序对齐；需在 solve 出解后调用）。

        Args: 无

        Returns:
            list: (n,) 全部变量取值（numpy 数组）。
        """
        return self.solver.get_solution()


    def set_bounds_bulk(self, var_list: List[Var], lbs: list, ubs: list) -> None:
        """批量修改上下界（用于按整解向量固定全部整数列）。

        Args:
            var_list (List[Var]): 变量对象列表。
            lbs (list): 新下界列表（与 var_list 等长）。
            ubs (list): 新上界列表（与 var_list 等长）。

        Returns:
            None
        """
        self.solver.set_bounds_bulk([v._solver_object for v in var_list], lbs, ubs)


    def set_vtype_bulk(self, var_list: List[Var], vtypes: list) -> None:
        """批量修改变量类型（用于整列松弛/恢复整数性）。

        Args:
            var_list (List[Var]): 变量对象列表。
            vtypes (list): 类型列表 'C'/'B'/'I'（与 var_list 等长）。

        Returns:
            None
        """
        self.solver.set_vtype_bulk([v._solver_object for v in var_list], vtypes)


    def write_lp(self, path: str) -> None:
        """导出 LP 文件（转求解器）。

        Args:
            path (str): 输出文件路径（按扩展名识别格式）。

        Returns:
            None
        """
        self.solver.write_lp(path)