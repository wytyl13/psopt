#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/16
@Author  : weiyutao
@File    : highs_adapter.py

HiGHS 开源求解器适配器（highspy，MIT 许可，pip 直装）。

与 gurobi 形态同构：highs_var / highs_linear_expression 自带运算符重载，
core 层 Expr 壳可直接透传，无需表达式包装层。

两个 HiGHS 特有口径（与 Gurobi 语义的差异，均已按项目跨求解器约定处理）：
1. 任何模型修改（改界/改类型）后 getSolution().value_valid 翻 False——
   本项目策略层依赖「改界后仍读旧解」（读解→固定→重解）模式，
   故 solve() 时整解缓存到 _sol_cache，get_value/get_solution 读缓存，
   与 cplex_adapter._x_cache 同方案。
2. addVariable 关键字是 type（不是 vtype）；Binary 无独立类型，
   用 kInteger + [0,1] 界表达（get_matrix 反推 'B' 按界判定）。
"""

from typing import Any, Dict, List, Optional
import time

import numpy as np
import scipy.sparse as sp

from .base import BaseSolver

try:
    import highspy
    HIGHS_AVAILABLE = True
except ImportError:
    HIGHS_AVAILABLE = False


class HighsAdapter(BaseSolver):
    """HiGHS 求解器适配器。"""

    # Gurobi 风格参数名 → HiGHS 选项名；预算单位：Gurobi=work，HiGHS=秒（数值直传，
    # 与 COPT/CPLEX 同口径）。未知键静默忽略（照 copt_adapter 先例）。
    _PARAM_MAP = {"MIPGap": "mip_rel_gap", "WorkLimit": "time_limit",
                  "TimeLimit": "time_limit", "Threads": "threads"}

    def __init__(self, mip_gap: Optional[float] = None, log_file: Optional[str] = None,
                 console_log: bool = True):
        """初始化 HiGHS 实例与日志选项。

        Args:
            mip_gap (Optional[float]): MIP 相对容差；None 用 HiGHS 默认。
            log_file (Optional[str]): 求解日志文件路径；None 不写文件。
            console_log (bool): 是否打印终端日志。

        Returns:
            None
        """
        super().__init__(mip_gap)
        if not HIGHS_AVAILABLE:
            raise ImportError("未安装 highspy，请先执行 `pip install highspy`。")

        self.model = highspy.Highs()
        if log_file:
            self.model.setOptionValue("log_file", log_file)
            self.model.setOptionValue("log_to_console", bool(console_log))
        elif not console_log:
            self.model.setOptionValue("output_flag", False)
        if self.mip_gap is not None:
            self.model.setOptionValue("mip_rel_gap", self.mip_gap)

        # solve 时刻的整解/目标/gap 缓存：模型修改后 value_valid 翻 False，
        # 策略层「读解→固定→重解」依赖修改后仍可读旧解
        self._sol_cache: Optional[np.ndarray] = None
        self._obj_cache: Optional[float] = None
        self._gap_cache: Optional[float] = None
        self._solve_seconds: float = 0.0

    # ─────────────────────────────────────────────────────────────────────────────
    # 基础接口（20 抽象方法）
    # ─────────────────────────────────────────────────────────────────────────────

    def set_param(self, key: str, value: Any) -> None:
        """设置 HiGHS 选项（Gurobi 风格键名经 _PARAM_MAP 映射，未知键忽略）。"""
        name = self._PARAM_MAP.get(key, key)
        self.model.setOptionValue(name, value)

    def get_num_vars(self) -> int:
        """返回当前模型变量总数。"""
        return self.model.getNumCol()

    def get_num_constrs(self) -> int:
        """返回当前模型约束总数。"""
        return self.model.getNumRow()

    def write_lp(self, path: str) -> None:
        """将模型导出为 LP 文件（按扩展名识别格式）。"""
        self.model.writeModel(path)

    def add_var(self, name: str, lb: float, ub: float, vtype: str) -> Any:
        """添加单个变量，返回 highs_var 对象。

        Args:
            name (str): 变量名称。
            lb (float): 变量下界。
            ub (float): 变量上界。
            vtype (str): 变量类型 ('C'=连续, 'B'=二进制, 'I'=整数)。

        Returns:
            Any: highs_var 对象（.index 为列号）。
        """
        vtype_map = {'C': highspy.HighsVarType.kContinuous,
                     'B': highspy.HighsVarType.kInteger,
                     'I': highspy.HighsVarType.kInteger}
        if vtype not in vtype_map:
            raise ValueError(f"未知的变量类型: {vtype}")
        # B 与 I 同为 kInteger，二进制性由 [0,1] 界表达（get_matrix 按界反推 'B'）
        return self.model.addVariable(lb=float(lb), ub=float(ub),
                                      type=vtype_map[vtype], name=name)

    def add_constr(self, lhs: Any, sense: str, rhs: Any, name: str = "") -> Any:
        """添加线性约束（lhs − rhs 经原生运算符合成表达式后灌行）。

        Args:
            lhs (Any): 约束左侧（highs_linear_expression / highs_var / 数）。
            sense (str): 约束符号 ('<=', '>=', '==')。
            rhs (Any): 约束右侧（同 lhs）。
            name (str): 约束名称（HiGHS 行名另经 passRowName 设置，辅助调试）。

        Returns:
            Any: 行号 int。
        """
        inf = highspy.kHighsInf
        diff = lhs - rhs                      # highs_linear_expression
        # x + x 会产生重复索引（idxs=[i,i]），聚合成 dict 再灌行
        coeffs: Dict[int, float] = {}
        for i, v in zip(diff.idxs, diff.vals):
            coeffs[int(i)] = coeffs.get(int(i), 0.0) + float(v)
        idx = np.array(sorted(coeffs), dtype=np.int32)
        val = np.array([coeffs[i] for i in idx], dtype=np.float64)
        # 纯变量表达式（两侧均无常数项）constant 为 None
        b = -(diff.constant if diff.constant is not None else 0.0)   # Σc·x >= rhs ⟺ Σc·x − rhs >= 0
        if sense == "<=":
            row = self.model.addRow(-inf, b, idx.size, idx, val)
        elif sense == ">=":
            row = self.model.addRow(b, inf, idx.size, idx, val)
        elif sense == "==":
            row = self.model.addRow(b, b, idx.size, idx, val)
        else:
            raise ValueError(f"未知的约束符号: {sense}")
        if name:
            self.model.passRowName(row, name)
        return row

    def set_objective(self, expr: Any, sense: str) -> None:
        """设置目标函数（系数灌列成本 + 常数走 offset）。"""
        if not hasattr(expr, "idxs"):        # 单变量目标
            expr = 1.0 * expr
        coeffs: Dict[int, float] = {}
        for i, v in zip(expr.idxs, expr.vals):
            coeffs[int(i)] = coeffs.get(int(i), 0.0) + float(v)
        n = self.model.getNumCol()
        self.model.changeColsCost(n, np.arange(n, dtype=np.int32),
                                  np.zeros(n, dtype=np.float64))
        if coeffs:
            idx = np.array(sorted(coeffs), dtype=np.int32)
            self.model.changeColsCost(idx.size, idx,
                                      np.array([coeffs[i] for i in idx], dtype=np.float64))
        # 纯变量表达式的 constant 为 None（非 0.0）
        self.model.changeObjectiveOffset(float(expr.constant) if expr.constant is not None else 0.0)
        if sense.lower() == "minimize":
            self.model.changeObjectiveSense(highspy.ObjSense.kMinimize)
        elif sense.lower() == "maximize":
            self.model.changeObjectiveSense(highspy.ObjSense.kMaximize)
        else:
            raise ValueError(f"未知的优化方向: {sense}")

    def relax_integers(self) -> None:
        """将所有整数/二进制变量松弛为连续变量（批量接口单次调用）。"""
        n = self.model.getNumCol()
        self.model.changeColsIntegrality(n, np.arange(n, dtype=np.int32),
                                         np.full(n, highspy.HighsVarType.kContinuous))

    def solve(self, options: Optional[Dict[str, Any]] = None) -> str:
        """执行求解并缓存整解/目标/gap。

        Args:
            options (Optional[Dict[str, Any]]): Gurobi 风格参数（MIPGap/WorkLimit/TimeLimit/Threads）。

        Returns:
            str: 求解状态字符串（'OPTIMAL' / 'INFEASIBLE' / 'INF_OR_UNBD' / 'UNBOUNDED' / 'TIME_LIMIT' / 'UNKNOWN'）。
        """
        if options:
            for key, value in options.items():
                self.set_param(key, value)
        t0 = time.perf_counter()
        self.model.run()
        self._solve_seconds = time.perf_counter() - t0
        sol = self.model.getSolution()
        if sol.value_valid:
            self._sol_cache = np.array(sol.col_value)
            self._obj_cache = float(self.model.getInfo().objective_function_value)
            self._gap_cache = float(self.model.getInfo().mip_gap)
        else:
            self._sol_cache = self._obj_cache = self._gap_cache = None
        status_map = {
            highspy.HighsModelStatus.kOptimal: "OPTIMAL",
            highspy.HighsModelStatus.kInfeasible: "INFEASIBLE",
            highspy.HighsModelStatus.kUnbounded: "UNBOUNDED",
            highspy.HighsModelStatus.kUnboundedOrInfeasible: "INF_OR_UNBD",
            highspy.HighsModelStatus.kTimeLimit: "TIME_LIMIT",
        }
        return status_map.get(self.model.getModelStatus(), "UNKNOWN")

    def get_value(self, var: Any) -> float:
        """获取变量求解后的取值（读 solve 时刻缓存）。"""
        if self._sol_cache is None:
            raise RuntimeError("当前无可行解（未求解成功或解已失效）")
        return float(self._sol_cache[var.index])

    def get_objval(self) -> Optional[float]:
        """返回目标函数当前值；无可行解时 None。"""
        return self._obj_cache

    def get_mip_gap(self) -> Optional[float]:
        """返回 MIP 相对 gap；LP（HiGHS 报 inf）与无可行解时 None，对齐 Gurobi。"""
        if self._gap_cache is None or not np.isfinite(self._gap_cache):
            return None
        return self._gap_cache

    def set_bounds(self, var: Any, lb: float, ub: float) -> None:
        """修改变量上下界（用于固定/解除固定变量）。"""
        self.model.changeColsBounds(1, np.array([var.index], dtype=np.int32),
                                    np.array([lb], dtype=np.float64),
                                    np.array([ub], dtype=np.float64))

    def set_vtype(self, var: Any, vtype: str) -> None:
        """修改变量类型（'C'=连续, 'B'/'I'=整数；二进制性由界表达）。"""
        t = (highspy.HighsVarType.kContinuous if vtype == 'C'
             else highspy.HighsVarType.kInteger)
        self.model.changeColIntegrality(var.index, t)

    # ─────────────────────────────────────────────────────────────────────────────
    # 截断窗口接口（8 方法）
    # ─────────────────────────────────────────────────────────────────────────────

    def get_matrix(self) -> Dict[str, Any]:
        """导出求解矩阵（截断窗口求解模式的操作对象）。

        列序 = addVariable 调用顺序；行序 = addRow 顺序。
        A 取 getLp().a_matrix_（kColwise 即 CSC 三元组），vtype 由 integrality_
        反推：整数且 [0,1] 界 → 'B'（与 add_var 的 B=整数+[0,1] 表达互逆）。

        Returns:
            Dict[str, Any]: {"A" csr_matrix (m×n), "rhs" (m,), "sense" (m,) '<'/'>'/'=',
                             "lb"/"ub" (n,), "vtype" (n,) 'C'/'B'/'I', "obj" (n,),
                             "obj_offset" float, "var_names" List[str]}
        """
        lp = self.model.getLp()
        n, m = lp.num_col_, lp.num_row_
        A = sp.csc_matrix((np.array(lp.a_matrix_.value_), np.array(lp.a_matrix_.index_),
                           np.array(lp.a_matrix_.start_)), shape=(m, n)).tocsr()
        rl = np.array(lp.row_lower_)
        ru = np.array(lp.row_upper_)
        sense = np.where(rl <= -highspy.kHighsInf + 1, '<',
                         np.where(ru >= highspy.kHighsInf - 1, '>', '='))
        rhs = np.where(sense == '<', ru, rl)
        # integrality_ 混合整数时满长 n；全连续时 HiGHS 清成空数组
        integrality = np.array(lp.integrality_)
        is_int = (integrality == highspy.HighsVarType.kInteger
                  if integrality.size == n else np.zeros(n, dtype=bool))
        lb, ub = np.array(lp.col_lower_), np.array(lp.col_upper_)
        vtype = np.where(is_int & (lb == 0.0) & (ub == 1.0), 'B',
                         np.where(is_int, 'I', 'C'))
        names = [self.model.getColName(j)[1] for j in range(n)]
        return {
            "A": A, "rhs": rhs, "sense": sense,
            "lb": lb, "ub": ub, "vtype": vtype,
            "obj": np.array(lp.col_cost_),
            "obj_offset": float(lp.offset_),
            "var_names": names,
        }

    def get_solution(self) -> np.ndarray:
        """批量取 solve 时刻解向量（与 get_matrix 列序对齐）。"""
        if self._sol_cache is None:
            raise RuntimeError("当前无可行解（未求解成功或解已失效）")
        return self._sol_cache

    def set_bounds_bulk(self, vars: List[Any], lbs: List[float], ubs: List[float]) -> None:
        """批量修改变量上下界（用于按整解向量固定全部整数列）。"""
        idx = np.array([v.index for v in vars], dtype=np.int32)
        self.model.changeColsBounds(idx.size, idx,
                                    np.asarray(lbs, dtype=np.float64),
                                    np.asarray(ubs, dtype=np.float64))

    def set_vtype_bulk(self, vars: List[Any], vtypes: List[str]) -> None:
        """批量修改变量类型（用于整列松弛/恢复整数性）。"""
        idx = np.array([v.index for v in vars], dtype=np.int32)
        types = np.array([highspy.HighsVarType.kContinuous if t == 'C'
                          else highspy.HighsVarType.kInteger for t in vtypes])
        self.model.changeColsIntegrality(idx.size, idx, types)

    def solve_submatrix(self, sub: Dict[str, Any], budget: float, gap: float, tag: str,
                        bin_path: Optional[str] = None):
        """passModel 矩阵灌入新建 HiGHS 实例并求解（窗口子模型）。

        Args:
            sub (Dict[str, Any]): 截断子模型各分量（A/rhs/sense/obj/lb/ub/vt/start）。
            budget (float): time_limit 秒预算（Gurobi 为 work 单位，此处秒并 ×3 换算，同 copt_adapter）。
            gap (float): 窗口子模型允许的 MIPGap。
            tag (str): 模型名（日志定位用）。
            bin_path (Optional[str]): 子模型 COPT bin 的保存路径；仅 COPT 后端实现，本后端忽略。

        Returns:
            tuple: (自由列取值 ndarray 或 None, mipgap 或 None, 状态字符串)。
        """
        h = highspy.Highs()
        h.setOptionValue("output_flag", False)
        # 2026-11-22：预算 ×3 换算——strategy 层预算沿 MATLAB/gurobi work 单位口径，HiGHS 当秒用且
        # 实测 MIP 慢 ~3 倍（24h 阶段 2 MILP 684.4s ≈ gurobi 3 倍），同款依据见 copt_adapter
        h.setOptionValue("time_limit", float(budget) * 3.0)
        h.setOptionValue("mip_rel_gap", gap)
        lp = highspy.HighsLp()
        lp.num_col_ = int(sub["lb"].size)
        lp.num_row_ = int(sub["rhs"].size)
        lp.col_cost_ = sub["obj"]
        lp.col_lower_ = sub["lb"]
        lp.col_upper_ = sub["ub"]
        inf = highspy.kHighsInf
        rl = np.full(lp.num_row_, -inf)
        ru = np.full(lp.num_row_, inf)
        ru[sub["sense"] == '<'] = sub["rhs"][sub["sense"] == '<']
        rl[sub["sense"] == '>'] = sub["rhs"][sub["sense"] == '>']
        eq = sub["sense"] == '='
        rl[eq] = ru[eq] = sub["rhs"][eq]
        lp.row_lower_, lp.row_upper_ = rl, ru
        Acsc = sub["A"].tocsc()
        lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
        lp.a_matrix_.start_ = Acsc.indptr.astype(np.int32)
        lp.a_matrix_.index_ = Acsc.indices.astype(np.int32)
        lp.a_matrix_.value_ = Acsc.data.astype(np.float64)
        is_int = np.isin(sub["vt"], ["B", "I"])
        if is_int.any():
            lp.integrality_ = np.where(is_int, highspy.HighsVarType.kInteger,
                                       highspy.HighsVarType.kContinuous)
        h.passModel(lp)
        # MIP start：整数列取整后整向量灌入（分数整数起点会被求解器丢弃，照 COPT 教训）
        start = np.array(sub["start"], dtype=np.float64)
        start[is_int] = np.round(start[is_int])
        h.setSolution(start.size, np.arange(start.size, dtype=np.int32), start)
        h.run()
        status_map = {
            highspy.HighsModelStatus.kOptimal: "OPTIMAL",
            highspy.HighsModelStatus.kInfeasible: "INFEASIBLE",
            highspy.HighsModelStatus.kUnboundedOrInfeasible: "INF_OR_UNBD",
            highspy.HighsModelStatus.kTimeLimit: "TIME_LIMIT",
        }
        status = status_map.get(h.getModelStatus(), "UNKNOWN")
        sol = h.getSolution()
        if not sol.value_valid:
            return None, None, f"{status}/WORK_LIMIT"
        return (np.array(sol.col_value),
                float(h.getInfo().mip_gap), status)

    def get_work(self) -> float:
        """返回上次 run 的墙钟秒数（Gurobi 为 work 单位，预算自适应同数值直传）。"""
        return self._solve_seconds

    def has_solution(self) -> bool:
        """当前是否持有可行解（读 solve 时刻缓存，修改模型后仍报 True，与 Gurobi 口径一致）。"""
        return self._sol_cache is not None
