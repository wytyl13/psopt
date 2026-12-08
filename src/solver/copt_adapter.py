#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/06 17:19
@Author  : niyilong and weiyutao
@File    : copt_adapter.py


COPT 求解器适配器。
基于 coptpy 库，API 设计与 Gurobi 高度相似。
"""

from typing import Any, Dict, List, Optional
import ctypes
import os
from pathlib import Path
import numpy as np
import scipy.sparse as sp
from .base import BaseSolver

try:
    import coptpy as cp
    from coptpy import COPT
    COPT_AVAILABLE = True
except ImportError:
    COPT_AVAILABLE = False


def _total_mem_mb() -> Optional[int]:
    """物理总内存（MB）；非 Windows 或读取失败返回 None。"""
    if os.name != "nt":
        return None

    class _MemStatus(ctypes.Structure):
        # MEMORYSTATUSEX 全字段（dwLength 须先置结构大小，GlobalMemoryStatusEx 才写入）
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    st = _MemStatus()
    st.dwLength = ctypes.sizeof(_MemStatus)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return int(st.ullTotalPhys // (1024 * 1024))
    return None


class CoptAdapter(BaseSolver):
    """COPT 求解器适配器。"""

    # 变量类型映射：core 层字符串 → COPT 常量
    _VTYPE_MAP = {
        "C": COPT.CONTINUOUS if COPT_AVAILABLE else None,
        "B": COPT.BINARY if COPT_AVAILABLE else None,
        "I": COPT.INTEGER if COPT_AVAILABLE else None,
    }

    # Gurobi 风格参数名 → COPT 参数映射（截断窗口策略传 Gurobi 名，两后端共用一套键）
    _PARAM_MAP = {
        "MIPGap": "RelGap",
        "WorkLimit": "TimeLimit",   # 预算单位口径：Gurobi=work 单位，COPT=秒，同数值直传
        "TimeLimit": "TimeLimit",
        "LogToConsole": "Logging",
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
        # 2026-11-22：Threads 用满逻辑核——COPT Threads=-1 自动模式实测封 8（服务器 40 核也只开 8）
        self.model.setParam(COPT.Param.Threads, os.cpu_count())

        # 行右端项与符号自记（COPT 无读回接口，get_matrix 依赖此表）；
        # 目标常数同理（对应 Gurobi 的 ObjCon）
        self._constr_meta: List[tuple] = []
        self._obj_const: float = 0.0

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
        self.model.setParam(self._PARAM_MAP.get(key, key), value)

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
        # 行右端项 = 右侧常数 − 左侧常数（求解器内部把两侧变量并进系数矩阵后的同款规范化）
        self._constr_meta.append((sense[0], self._const_of(rhs) - self._const_of(lhs)))
        return constr

    @staticmethod
    def _const_of(side: Any) -> float:
        """取约束一侧的常数项（数字直接转 float，表达式读 getConstant，裸变量为 0）。

        coptpy 的 Var 对未知属性抛 CoptError 而非 AttributeError，裸变量必须
        先按类型排除，不能靠 getattr 默认值兜底。

        Args:
            side (Any): 约束一侧（数字 / coptpy 表达式 / 裸变量）。

        Returns:
            float: 常数项。
        """
        if isinstance(side, (int, float)):
            return float(side)
        if isinstance(side, cp.Var):
            return 0.0
        get = getattr(side, "getConstant", None)
        return float(get()) if callable(get) else 0.0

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
        # 目标常数自记（COPT 把常数留在 objval 里，get_matrix 需要单独给出，对齐 Gurobi ObjCon）
        self._obj_const = self._const_of(expr)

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
                    # Gurobi 名先映射（MIPGap→RelGap 等）；无对应的（MIPFocus 等）忽略
                    self.model.setParam(self._PARAM_MAP.get(key, key), value)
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


    def get_matrix(self) -> Dict[str, Any]:
        """导出求解矩阵（截断窗口求解模式的操作对象）。

        系数矩阵与列属性读自 COPT；行右端项/符号用 add_constr 自记表
        （COPT 无读回接口）；目标常数为 set_objective 自记值（对齐 Gurobi ObjCon）。
        列序 = addVar 调用顺序，行序 = addConstr 顺序；COPT 的 vtype 属性
        本就返回 'C'/'B'/'I' 字符，与项目口径一致。

        Args: 无

        Returns:
            Dict[str, Any]: {"A": csr_matrix, "rhs"/"sense": ndarray（'<'/'>'/'='）,
                             "lb"/"ub"/"vtype"/"obj": ndarray, "obj_offset": float,
                             "var_names": List[str]}（详见 BaseSolver.get_matrix）。
        """
        assert len(self._constr_meta) == self.model.rows, "行数与自记约束表不一致"
        vars = self.model.getVars()
        return {
            "A": sp.csr_matrix(self.model.getA()),
            "rhs": np.array([r for _, r in self._constr_meta]),
            "sense": np.array([s for s, _ in self._constr_meta]),
            "lb": np.array([v.lb for v in vars]),
            "ub": np.array([v.ub for v in vars]),
            "vtype": np.array([v.vtype for v in vars]),
            "obj": np.array([v.getInfo(COPT.Info.Obj) for v in vars]),
            "obj_offset": self._obj_const,
            "var_names": [v.name for v in vars],
        }


    def get_solution(self) -> np.ndarray:
        """批量取当前解向量（与 get_matrix 的列序对齐；需在 solve 出解后调用）。

        Args: 无

        Returns:
            np.ndarray: (n,) 全部变量取值。
        """
        return np.array([v.x for v in self.model.getVars()])


    def set_bounds_bulk(self, vars: List[Any], lbs: List[float], ubs: List[float]) -> None:
        """批量修改变量上下界（COPT 无批量 setAttr，逐个设置）。

        Args:
            vars (List[Any]): COPT 原生变量对象列表。
            lbs (List[float]): 新下界列表（与 vars 等长）。
            ubs (List[float]): 新上界列表（与 vars 等长）。

        Returns:
            None
        """
        for var, lb, ub in zip(vars, lbs, ubs):
            var.lb = lb
            var.ub = ub


    def set_vtype_bulk(self, vars: List[Any], vtypes: List[str]) -> None:
        """批量修改变量类型（COPT 无批量 setAttr，逐个设置）。

        Args:
            vars (List[Any]): COPT 原生变量对象列表。
            vtypes (List[str]): 类型列表 'C'/'B'/'I'（与 vars 等长）。

        Returns:
            None
        """
        for var, vtype in zip(vars, vtypes):
            var.vtype = self._VTYPE_MAP[vtype]


    def solve_submatrix(self, sub: Dict[str, Any], budget: float, gap: float, tag: str,
                        bin_path: Optional[str] = None):
        """建 COPT 子模型并求解（矩阵经 loadMatrix 一次灌入，热启动 setMipStart）。

        Gurobi 版的 MIPFocus/Heuristics/DualReductions 无 COPT 对应参数，不设。

        Args:
            sub (Dict[str, Any]): 截断子模型各分量（A/rhs/sense/obj/lb/ub/vt/start）。
            budget (float): TimeLimit 预算（秒；Gurobi 侧同数值为 work 单位，适配器内 ×3 换算，
                依据 COPT 本题实测慢 2~3 倍：168h 求解段 340s vs 483s、8760 全程 ~4h vs ~13h）。
            gap (float): 窗口子模型允许的 MIPGap（RelGap）。
            tag (str): 模型名（日志定位用）。
            bin_path (Optional[str]): 子模型 COPT bin 的保存路径（求解前写出，目录不存在自动建，
                同名覆盖；bin 含模型与求解参数，不含 MIP start 和变量名）；None 不保存。

        Returns:
            tuple: (自由列取值 ndarray 或 None, mipgap 或 None, 状态字符串)。
        """
        m = self.env.createModel(f"trunc_{tag}")
        m.setParam(COPT.Param.Logging, 0)
        # 2026-11-22：窗口子模型同主模型，Threads 用满逻辑核（自动模式封 8 见 __init__ 同日注释）。
        # 2026-11-23：大子模型（全周期回退 ~559 万行）压回 8 线程——MIP 内存随线程数线性涨，
        # 40 线程顶爆服务器提交内存（1104h 实测 COPT_ERROR: MEMORY），8 为 11-22 两次回退成功实证值
        _threads = os.cpu_count() if sub["A"].shape[0] < 1_000_000 else min(8, os.cpu_count())
        m.setParam(COPT.Param.Threads, _threads)
        # 2026-11-22：预算 ×3 换算——strategy 层预算沿 MATLAB/gurobi work 单位口径，COPT 当秒用且实测慢
        # 2~3 倍，同数值对 COPT 不公平（8760 部分窗口吃满预算超时收工、gap 2~3% 被采信）
        m.setParam(COPT.Param.TimeLimit, float(budget) * 3.0)
        m.setParam(COPT.Param.RelGap, gap)
        # 2026-11-22：COPT 8760 trunc 两个专项（决策见同日会话）——
        # MemLimit：内存到顶优雅停（返回状态），替代 OOM 抛 CoptError 杀进程（全周期回退档 5.6M 行实测必触顶）。
        # 单位 MB（实测：10/100 秒退无解，1024 起正常）。2026-11-23：写死 10240（笔记本 15.7G 口径）把服务器
        # 128G 也封在 10G，回退档必触顶、死角窗三档全败（1104h 实测），改按物理内存 ×0.65 自动定：
        # 笔记本约 10.4G 与原值相当（主进程约 3G 留余量），服务器约 85G 回退档放行；读不到则不设
        # RoundingHeurLevel/FAPHeurLevel：取整启发式/可行性泵拉满，治"窗口可行但默认启发式找不到整数可行解"
        # （2026-11-22 诊断：1776h 供暖边界窗可行——上一窗接受解即可行点，COPT 三档 1080s 无 incumbent）
        _mem = _total_mem_mb()
        if _mem:
            m.setParam(COPT.Param.MemLimit, _mem * 0.65)
        m.setParam(COPT.Param.RoundingHeurLevel, 3)
        m.setParam(COPT.Param.FAPHeurLevel, 4)
        # '<'/'>'/'=' → 行区间 [row_lb, row_ub]（loadMatrix 口径）
        rhs = sub["rhs"].astype(float)
        sense = sub["sense"]
        row_lb = np.where(sense == ">", rhs, -COPT.INFINITY)
        row_ub = np.where(sense == "<", rhs, COPT.INFINITY)
        eq = sense == "="
        row_lb[eq], row_ub[eq] = rhs[eq], rhs[eq]
        m.loadMatrix(sub["obj"], sub["A"].tocsc(), row_lb, row_ub,
                     sub["lb"], sub["ub"], vtype=sub["vt"])
        if bin_path:
            # 窗口子模型存档（run_full --trunc-save-bin）：写的就是下面要解的这个模型
            Path(bin_path).parent.mkdir(parents=True, exist_ok=True)
            m.writeBin(bin_path)
        if sub["start"] is not None:
            # 整数列取整后再喂 MIP start：Gurobi 会内部修复分数起点，
            # COPT 遇分数整数起点大概率整份丢弃，热启动失效（168h 首窗 gap 77% 的根因）
            start = np.asarray(sub["start"], dtype=float).copy()
            int_cols = np.isin(sub["vt"], ["B", "I"])
            start[int_cols] = np.round(start[int_cols])
            m.setMipStart(m.getVars(), list(start))
        # 2026-11-22：求解异常（如超 MemLimit 前的内存分配失败）按该档失败处理，不再裸崩丢整跑进度
        try:
            m.solve()
        except cp.CoptError as exc:
            return None, None, f"COPT_ERROR:{exc}"
        status_map = {
            COPT.OPTIMAL: "OPTIMAL",
            COPT.INFEASIBLE: "INFEASIBLE",
            COPT.INF_OR_UNB: "INF_OR_UNBD",
            COPT.UNBOUNDED: "UNBOUNDED",
            COPT.TIMEOUT: "TIME_LIMIT",
        }
        status = status_map.get(m.status, "UNKNOWN")
        try:
            xs = np.array([v.x for v in m.getVars()])
        except Exception:
            return None, None, f"{status}/TIME_LIMIT"
        mip_gap = None
        try:
            obj, bnd = m.objval, m.bestbnd
            if obj != 0:
                mip_gap = (obj - bnd) / abs(obj)
        except Exception:
            pass
        return xs, mip_gap, status


    def get_work(self) -> float:
        """返回上次 solve 的求解耗时（秒；Gurobi 侧为 work 单位），供预算自适应。

        Returns:
            float: 求解耗时。
        """
        return float(self.model.SolvingTime)


    def has_solution(self) -> bool:
        """当前模型是否持有可行解（超时/中断后判断有无 incumbent）。

        Returns:
            bool: 解属性可读 True，否则 False。
        """
        vars = self.model.getVars()
        if not vars:
            return False
        try:
            vars[0].x
            return True
        except Exception:
            return False
