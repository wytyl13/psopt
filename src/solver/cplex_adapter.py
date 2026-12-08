#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/16
@Author  : weiyutao
@File    : cplex_adapter.py

CPLEX 求解器适配器。
基于 cplex 22.1 经典 Python API（索引/矩阵式，无原生表达式对象）。

与 gurobi/copt 适配器的关键差异：cplex 的 variables.add 返回 int 索引，而 core 层
Expr 壳把 +、-、* 运算透传给 _solver_object 自身——int 索引透传会静默坍缩成整数
算术（不报错、结果全错，见 tests/core/test_expr_solver_reality.py），故本适配器
自带 _CpxVar/_CpxLinExpr 表达式层承接线性代数，经 SparsePair 下发。
"""

import itertools
import os
import time
from typing import Any, Dict, List, Optional

import numpy as np
import scipy.sparse as sp

from .base import BaseSolver

try:
    import cplex
    from cplex.exceptions import CplexError
    CPLEX_AVAILABLE = True
except ImportError:
    CPLEX_AVAILABLE = False

# numpy 标量：np.float64 是 float 子类，np.int64 不是 int 子类，须单列
_NUM = (int, float, np.integer, np.floating)


def _to_lin(x: Any) -> "_CpxLinExpr":
    """数字/变量/表达式统一转为内部线性表达式。

    Args:
        x (Any): 数字 / _CpxVar / _CpxLinExpr。

    Returns:
        _CpxLinExpr: 归一后的表达式。
    """
    if isinstance(x, _CpxLinExpr):
        return x
    if isinstance(x, _CpxVar):
        return _CpxLinExpr({x.idx: 1.0})
    if isinstance(x, _NUM):
        return _CpxLinExpr(const=float(x))
    raise TypeError(f"CPLEX 表达式层不支持的运算对象: {type(x)}")


class _CpxVar:
    """变量包装：仅携带 cplex 列索引，线性运算全部转交 _CpxLinExpr。"""

    __slots__ = ("idx",)

    def __init__(self, idx: int):
        self.idx = idx

    def __add__(self, other):
        return _CpxLinExpr({self.idx: 1.0}) + other

    __radd__ = __add__

    def __sub__(self, other):
        return _CpxLinExpr({self.idx: 1.0}) - other

    def __rsub__(self, other):
        return _to_lin(other) - _CpxLinExpr({self.idx: 1.0})

    def __mul__(self, other):
        return _CpxLinExpr({self.idx: 1.0}) * other

    __rmul__ = __mul__

    def __truediv__(self, other):
        return _CpxLinExpr({self.idx: 1.0}) / other

    def __neg__(self):
        return _CpxLinExpr({self.idx: -1.0})


class _CpxLinExpr:
    """内部线性表达式：coeffs（列索引→系数）+ const（常数项）。

    只支持线性运算；变量×变量为非线性，直接报错（本项目为 MILP）。
    """

    __slots__ = ("coeffs", "const")

    def __init__(self, coeffs: Optional[Dict[int, float]] = None, const: float = 0.0):
        self.coeffs = dict(coeffs) if coeffs else {}
        self.const = float(const)

    def __add__(self, other: Any) -> "_CpxLinExpr":
        o = _to_lin(other)
        e = _CpxLinExpr(self.coeffs, self.const)
        for i, c in o.coeffs.items():
            e.coeffs[i] = e.coeffs.get(i, 0.0) + c
        e.const += o.const
        return e

    __radd__ = __add__

    def __sub__(self, other: Any) -> "_CpxLinExpr":
        o = _to_lin(other)
        e = _CpxLinExpr(self.coeffs, self.const)
        for i, c in o.coeffs.items():
            e.coeffs[i] = e.coeffs.get(i, 0.0) - c
        e.const -= o.const
        return e

    def __rsub__(self, other: Any) -> "_CpxLinExpr":
        return _to_lin(other) - self

    def __mul__(self, other: Any) -> "_CpxLinExpr":
        if not isinstance(other, _NUM):
            raise ValueError("变量×变量为非线性运算，本项目 MILP 不支持")
        f = float(other)
        return _CpxLinExpr({i: c * f for i, c in self.coeffs.items()}, self.const * f)

    __rmul__ = __mul__

    def __truediv__(self, other: Any) -> "_CpxLinExpr":
        if not isinstance(other, _NUM):
            raise TypeError("表达式只能除以数字")
        return self * (1.0 / float(other))

    def __neg__(self) -> "_CpxLinExpr":
        return _CpxLinExpr({i: -c for i, c in self.coeffs.items()}, -self.const)


class CplexAdapter(BaseSolver):
    """CPLEX 求解器适配器。"""

    # core 层 sense → cplex 行符号（add_constr 用，反向映射见 _ROW_SENSE_MAP）
    _SENSE_MAP = {"<=": "L", ">=": "G", "==": "E"}

    # Gurobi 风格参数名 → cplex 参数点路径（截断窗口策略与 run_full 传 Gurobi 名，
    # 三后端共用一套键）；预算单位口径：Gurobi=work 单位，CPLEX/COPT=秒，同数值直传
    _PARAM_MAP = {
        "MIPGap": "mip.tolerances.mipgap",
        "WorkLimit": "timelimit",
        "TimeLimit": "timelimit",
        "Threads": "threads",
    }

    def __init__(self, mip_gap: Optional[float] = None, log_file: Optional[str] = None,
                 console_log: bool = True):
        """初始化 CPLEX 模型容器。

        Args:
            mip_gap (Optional[float]): MIP 相对容差；None 用 CPLEX 默认（1e-4）。
            log_file (Optional[str]): 求解日志文件路径；None 关闭日志。
            console_log (bool): 是否输出控制台日志（CPLEX 日志流即控制台，
                默认已静默，本参数为对齐三适配器签名保留）。

        Returns:
            None
        """
        super().__init__(mip_gap)
        if not CPLEX_AVAILABLE:
            raise ImportError(
                "未安装 cplex（22.1.0 仅支持 Python 3.7~3.10），"
                "请将 cplex 包解压到当前环境 site-packages。"
            )
        self.model = cplex.Cplex()
        # 日志流默认静默；传 log_file 时日志与求解结果双写文件。
        # cplex 流接口只收打开的文件对象（传路径报 TypeError "no write method"），
        # 句柄随适配器持有，进程退出时随环境销毁
        self._log_handle = open(log_file, "w", encoding="utf-8") if log_file else None
        if self._log_handle:
            self.model.set_log_stream(self._log_handle)
            self.model.set_results_stream(self._log_handle)
        else:
            self.model.set_log_stream(None)
            self.model.set_results_stream(None)
        self.model.set_warning_stream(None)

        # 上次 solve 的墙钟耗时（get_work 口径；COPT 同为秒，Gurobi 为 work 单位）
        self._solve_seconds = 0.0
        # 上次 solve 的整包解缓存（CPLEX 改界/改类型后解即失效，见 solve 注释）
        self._x_cache: Optional[np.ndarray] = None

        if self.mip_gap is not None:
            self.model.parameters.mip.tolerances.mipgap.set(self.mip_gap)

    def set_param(self, key: str, value: Any) -> None:
        """设置 CPLEX 参数；Gurobi 风格参数名先映射到 cplex 点路径。

        无对应的 Gurobi 专属参数（Method/NodefileStart/MIPFocus 等）忽略，
        与 COPT 适配器的 try/except 忽略口径一致。
        """
        try:
            node = self.model.parameters
            for part in self._PARAM_MAP.get(key, key).split("."):
                node = getattr(node, part)
            node.set(value)
        except AttributeError:
            pass

    def get_num_vars(self) -> int:
        """返回当前模型变量总数。"""
        return self.model.variables.get_num()

    def get_num_constrs(self) -> int:
        """返回当前模型约束总数。"""
        return self.model.linear_constraints.get_num()

    def write_lp(self, path: str) -> None:
        """将模型导出为 LP 文件（write 按扩展名识别格式）。"""
        self.model.write(path)

    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> _CpxVar:
        """添加单个变量，返回 _CpxVar 包装（携带列索引）。

        CPLEX 以 1e20 为无穷，inf 须先夹到该量级；变量类型字母与项目口径同为
        'C'/'B'/'I'，直接透传。
        """
        if vtype not in ("C", "B", "I"):
            raise ValueError(f"未知的变量类型: {vtype}")
        lb = max(float(lb), -cplex.infinity)
        ub = min(float(ub), cplex.infinity)
        idx = self.model.variables.add(
            names=[name], lb=[lb], ub=[ub], types=[vtype]
        )[0]
        return _CpxVar(idx)

    def add_constr(self, lhs: Any, sense: str, rhs: Any, name: str = "") -> int:
        """添加线性约束：两侧归一为内部表达式，合并成 SparsePair + 右端项。

        行右端项 = 右侧常数 − 左侧常数（两侧变量并入系数矩阵后的同款规范化，
        与 COPT 适配器 _const_of 口径一致）。逐条 add 的每行跨一次 C 接口，
        8760 全年约 510 万行的构建耗时会显著高于 gurobipy——ponytail: 真跑
        8760 cplex 再按行缓冲批量灌入改造。

        Args:
            lhs (Any): 左侧（数字 / _CpxVar / _CpxLinExpr）。
            sense (str): 约束符号 ('<=', '>=', '==')。
            rhs (Any): 右侧（同 lhs）。
            name (str): 约束名称（cplex 行名不参与取数，忽略）。

        Returns:
            int: 行索引。
        """
        if sense not in self._SENSE_MAP:
            raise ValueError(f"未知的约束符号: {sense}")
        l, r = _to_lin(lhs), _to_lin(rhs)
        coeffs = {i: c for i, c in l.coeffs.items() if c != 0.0}
        for i, c in r.coeffs.items():
            v = coeffs.get(i, 0.0) - c
            if v == 0.0:
                coeffs.pop(i, None)
            else:
                coeffs[i] = v
        ind = sorted(coeffs)
        self.model.linear_constraints.add(
            lin_expr=[cplex.SparsePair(ind, [coeffs[i] for i in ind])],
            senses=[self._SENSE_MAP[sense]],
            rhs=[r.const - l.const],
        )
        return self.model.linear_constraints.get_num() - 1

    def set_objective(self, expr: Any, sense: str) -> None:
        """设置目标函数（线性系数 + 常数偏移，对齐 Gurobi ObjCon 口径）。"""
        lin = _to_lin(expr)
        if sense.lower() == "minimize":
            self.model.objective.set_sense(self.model.objective.sense.minimize)
        elif sense.lower() == "maximize":
            self.model.objective.set_sense(self.model.objective.sense.maximize)
        else:
            raise ValueError(f"未知的优化方向: {sense}")
        coeffs = {i: c for i, c in lin.coeffs.items() if c != 0.0}
        self.model.objective.set_linear(list(coeffs.items()))
        self.model.objective.set_offset(lin.const)

    def relax_integers(self) -> None:
        """将所有二进制/整数变量松弛为连续变量（批量 set_types）。"""
        relax = [(i, "C") for i, t in enumerate(self.model.variables.get_types())
                 if t in ("B", "I")]
        if relax:
            self.model.variables.set_types(relax)

    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        """执行求解；options 键为 Gurobi 风格参数名（经 _PARAM_MAP 映射）。

        Returns:
            str: 'OPTIMAL' / 'INFEASIBLE' / 'INF_OR_UNBD' / 'UNBOUNDED' /
                 'TIME_LIMIT' / 'UNKNOWN'。
        """
        if options:
            for key, value in options.items():
                self.set_param(key, value)
        t0 = time.perf_counter()
        self.model.solve()
        self._solve_seconds = time.perf_counter() - t0
        # CPLEX 语义：任何模型修改（改界/改类型/加行列）后解即失效，再读值报 1217；
        # Gurobi 的解修改后仍可读，策略层按此契约边读解边修模型（如五阶段逐台 fix
        # 二进制）。故 solve 出解即整包缓存，get_value/get_solution/has_solution
        # 读缓存对齐契约——顺带把逐变量取值合并为一次批量调用。
        try:
            self._x_cache = np.array(self.model.solution.get_values())
        except CplexError:
            self._x_cache = None

        s = self.model.solution.status
        st = self.model.solution.get_status()
        status_map = {
            s.optimal: "OPTIMAL", s.optimal_tolerance: "OPTIMAL",
            s.MIP_optimal: "OPTIMAL",
            s.infeasible: "INFEASIBLE", s.MIP_infeasible: "INFEASIBLE",
            s.infeasible_or_unbounded: "INF_OR_UNBD",
            s.MIP_infeasible_or_unbounded: "INF_OR_UNBD",
            s.unbounded: "UNBOUNDED", s.MIP_unbounded: "UNBOUNDED",
            s.MIP_time_limit_feasible: "TIME_LIMIT",
            s.MIP_time_limit_infeasible: "TIME_LIMIT",
            s.abort_time_limit: "TIME_LIMIT",
            s.MIP_abort_feasible: "TIME_LIMIT",
            s.MIP_abort_infeasible: "TIME_LIMIT",
        }
        return status_map.get(st, "UNKNOWN")

    def get_value(self, var: _CpxVar) -> float:
        """获取变量在求解后的数值（读 solve 缓存，模型修改后仍可读）。"""
        if self._x_cache is not None:
            return float(self._x_cache[var.idx])
        return self.model.solution.get_values(var.idx)  # 无解时保持 1217 异常口径

    def get_objval(self) -> Optional[float]:
        """返回目标函数当前值；无可行解时 None。"""
        try:
            return self.model.solution.get_objective_value()
        except CplexError:
            return None

    def get_mip_gap(self) -> Optional[float]:
        """返回 MIP 相对 gap；LP 求解或无可行解时 None。"""
        try:
            return float(self.model.solution.MIP.get_mip_relative_gap())
        except CplexError:
            return None

    def set_bounds(self, var: _CpxVar, lb: float, ub: float) -> None:
        """修改变量上下界（用于固定/解除固定变量）。"""
        self.model.variables.set_lower_bounds([(var.idx, lb)])
        self.model.variables.set_upper_bounds([(var.idx, ub)])

    def set_vtype(self, var: _CpxVar, vtype: str) -> None:
        """修改变量类型（用于五阶段策略中的松弛与恢复）。"""
        self.model.variables.set_types([(var.idx, vtype)])

    def get_matrix(self) -> Dict[str, Any]:
        """导出求解矩阵（截断窗口求解模式的操作对象）。

        系数矩阵由 get_rows() 的 SparsePair 列表逐行拼接（cplex 无整矩阵读回
        接口）；列序 = 变量添加序（列索引即添加序），行序 = 约束添加序；
        行符号 'L'/'G'/'E' 反映射为 '<'/'>'/'='；objective.get_linear()
        返回含零系数的稠密列表。

        Returns:
            Dict[str, Any]: {"A": csr_matrix, "rhs"/"sense": ndarray（'<'/'>'/'='）,
                             "lb"/"ub"/"vtype"/"obj": ndarray, "obj_offset": float,
                             "var_names": List[str]}（详见 BaseSolver.get_matrix）。
        """
        rows = self.model.linear_constraints.get_rows()
        m = len(rows)
        n = self.model.variables.get_num()
        lens = np.fromiter((len(r.ind) for r in rows), dtype=np.int64, count=m)
        indptr = np.concatenate(([0], np.cumsum(lens)))
        nnz = int(indptr[-1])
        ind = np.fromiter(itertools.chain.from_iterable(r.ind for r in rows),
                          dtype=np.int32, count=nnz)
        val = np.fromiter(itertools.chain.from_iterable(r.val for r in rows),
                          dtype=float, count=nnz)
        row_sense = {"L": "<", "G": ">", "E": "="}
        return {
            "A": sp.csr_matrix((val, ind, indptr), shape=(m, n)),
            "rhs": np.array(self.model.linear_constraints.get_rhs()),
            "sense": np.array([row_sense[s]
                               for s in self.model.linear_constraints.get_senses()]),
            "lb": np.array(self.model.variables.get_lower_bounds()),
            "ub": np.array(self.model.variables.get_upper_bounds()),
            "vtype": np.array(self.model.variables.get_types()),
            "obj": np.array(self.model.objective.get_linear()),
            "obj_offset": float(self.model.objective.get_offset()),
            "var_names": self.model.variables.get_names(),
        }

    def get_solution(self) -> np.ndarray:
        """批量取当前解向量（与 get_matrix 的列序对齐；读 solve 缓存）。"""
        if self._x_cache is not None:
            return self._x_cache.copy()
        return np.array(self.model.solution.get_values())

    def set_bounds_bulk(self, vars: List[_CpxVar], lbs: List[float],
                        ubs: List[float]) -> None:
        """批量修改变量上下界（cplex 原生支持 (索引, 值) 对列表）。"""
        self.model.variables.set_lower_bounds([(v.idx, lb)
                                               for v, lb in zip(vars, lbs)])
        self.model.variables.set_upper_bounds([(v.idx, ub)
                                               for v, ub in zip(vars, ubs)])

    def set_vtype_bulk(self, vars: List[_CpxVar], vtypes: List[str]) -> None:
        """批量修改变量类型（cplex 原生支持 (索引, 类型) 对列表）。"""
        self.model.variables.set_types([(v.idx, t)
                                        for v, t in zip(vars, vtypes)])

    def solve_submatrix(self, sub: Dict[str, Any], budget: float, gap: float,
                        tag: str, bin_path: Optional[str] = None):
        """建 CPLEX 子模型并求解（矩阵逐行 SparsePair 灌入，热启动 MIP_starts）。

        Gurobi 版的 MIPFocus/Heuristics/DualReductions 无 CPLEX 对应参数，不设
        （与 COPT 版同口径）。

        Args:
            sub (Dict[str, Any]): 截断子模型各分量（A/rhs/sense/obj/lb/ub/vt/start）。
            budget (float): timelimit 预算（秒；Gurobi 侧同数值为 work 单位）。
            gap (float): 窗口子模型允许的 MIPGap（mip.tolerances.mipgap）。
            tag (str): 模型名（日志定位用）。
            bin_path (Optional[str]): 子模型 COPT bin 的保存路径；仅 COPT 后端实现，本后端忽略。

        Returns:
            tuple: (自由列取值 ndarray 或 None, mipgap 或 None, 状态字符串)。
        """
        m = cplex.Cplex()
        m.set_log_stream(None)
        m.set_results_stream(None)
        m.set_warning_stream(None)
        m.parameters.timelimit.set(float(budget))
        m.parameters.mip.tolerances.mipgap.set(gap)
        # 2026-11-23：大子模型（全周期回退 ~559 万行）压 8 线程——MIP 内存随线程数线性涨，防 40 线程
        # 顶爆提交内存（COPT 1104h 实证）；小窗口子模型维持默认全核（同 copt_adapter）
        m.parameters.threads.set(
            os.cpu_count() if sub["A"].shape[0] < 1_000_000 else min(8, os.cpu_count()))
        # inf 夹到 cplex 无穷量级（1e20），矩阵分量可能来自外部 ndarray
        lb = np.maximum(sub["lb"], -cplex.infinity)
        ub = np.minimum(sub["ub"], cplex.infinity)
        m.variables.add(obj=list(map(float, sub["obj"])), lb=list(map(float, lb)),
                        ub=list(map(float, ub)), types=list(sub["vt"]))
        A = sub["A"].tocsr()
        lin_expr = [cplex.SparsePair(A.indices[s:e].tolist(), A.data[s:e].tolist())
                    for s, e in zip(A.indptr[:-1], A.indptr[1:])]
        col_sense = {"<": "L", ">": "G", "=": "E"}
        m.linear_constraints.add(
            lin_expr=lin_expr,
            senses=[col_sense[c] for c in sub["sense"]],
            rhs=list(map(float, sub["rhs"])),
        )
        if sub["start"] is not None:
            # 整数列取整后再喂 MIP start：COPT 遇分数整数起点大概率整份丢弃，
            # 热启动失效（168h 首窗 gap 77% 的根因），CPLEX 同样先取整
            start = np.asarray(sub["start"], dtype=float).copy()
            int_cols = np.isin(sub["vt"], ["B", "I"])
            start[int_cols] = np.round(start[int_cols])
            m.MIP_starts.add([list(range(A.shape[1])), list(start)],
                             m.MIP_starts.effort_level.auto)
        m.solve()
        s = m.solution.status
        st = m.solution.get_status()
        status_map = {
            s.optimal: "OPTIMAL", s.optimal_tolerance: "OPTIMAL",
            s.MIP_optimal: "OPTIMAL",
            s.infeasible: "INFEASIBLE", s.MIP_infeasible: "INFEASIBLE",
            s.infeasible_or_unbounded: "INF_OR_UNBD",
            s.MIP_infeasible_or_unbounded: "INF_OR_UNBD",
            s.unbounded: "UNBOUNDED", s.MIP_unbounded: "UNBOUNDED",
            s.MIP_time_limit_feasible: "TIME_LIMIT",
            s.MIP_time_limit_infeasible: "TIME_LIMIT",
            s.abort_time_limit: "TIME_LIMIT",
            s.MIP_abort_feasible: "TIME_LIMIT",
            s.MIP_abort_infeasible: "TIME_LIMIT",
        }
        status = status_map.get(st, "UNKNOWN")
        try:
            feasible = m.solution.is_primal_feasible()
        except CplexError:
            feasible = False
        if not feasible:
            return None, None, f"{status}/TIME_LIMIT"
        xs = np.array(m.solution.get_values())
        mip_gap = None
        try:
            mip_gap = float(m.solution.MIP.get_mip_relative_gap())
        except CplexError:
            pass
        return xs, mip_gap, status

    def get_work(self) -> float:
        """返回上次 solve 的墙钟耗时（秒；Gurobi 侧为 work 单位），供预算自适应。"""
        return self._solve_seconds

    def has_solution(self) -> bool:
        """当前模型是否持有可行解（以上次 solve 是否缓存到解为准）。"""
        return self._x_cache is not None
