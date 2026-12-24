#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/10
@Author  : weiyutao
@File    : trunc_strategy.py

截断窗口求解模式（模式 B，参照 doc/matlab/synergy_hainan_30_quick_gurobi_trunc.m L1605-1966）。
本文件先落矩阵列号 → 小时编号的映射；后续截断子模型、检修阶段等在此基础上迭代。
"""

from typing import List, Optional
import os
import numpy as np

from ..core.model import Model
from ..config import MAINTENANCE_METHOD
from ..solver.gurobi_solver import GurobiAdapter


# 键末位是 int 但不是小时的变量组（E_hydro_curt_{uid} 键为 (uid, s)，周期弃水，
# 按 MATLAB columnHour 口径归 0）。新增此类组须登记在此，否则映射断言会拦截。
_NON_HOURLY_GROUPS = ("E_hydro_curt",)


def build_column_hours(model: Model, var_names: List[str], T: Optional[int] = None) -> np.ndarray:
    """按变量组索引键生成矩阵列号到小时编号的映射。

    规则：逐时变量组索引末位是 t → 末位即小时（0-based）；初值/初态类（键 (uid,)，
    末位为字符串）与标量变量 → -1（与小时无关，各窗始终可调，MATLAB L1625 口径）；
    例外组见 _NON_HOURLY_GROUPS。

    Args:
        model (Model): 已建完的模型（读 _vars 登记表，不动求解器）。
        var_names (List[str]): get_matrix 返回的列序变量全名。
        T (Optional[int]): 周期小时数（用于小时值域断言）；None 时跳过断言，
            供调用方先映射再反推 T。

    Returns:
        np.ndarray: (n,) 每列的小时编号，非逐时列为 -1。
    """
    col_of = {name: i for i, name in enumerate(var_names)}
    hours = np.full(len(var_names), -1, dtype=np.int64)

    n_registered = 0
    for group, entry in model._vars.items():
        is_dict = isinstance(entry, dict)
        items = entry.items() if is_dict else {(): entry}.items()
        n_registered += len(items)
        for key, var in items:
            h = -1
            if is_dict and key and not group.startswith(_NON_HOURLY_GROUPS):
                last = key[-1]
                if isinstance(last, (int, np.integer)):
                    if T is not None:
                        assert 0 <= last < T, \
                            f"{var.name}: 键末位 {last} 超出 [0,{T})，若非小时请登记 _NON_HOURLY_GROUPS"
                    h = last
                # 末位为字符串（(uid,) 初值/初态类）→ 保持 -1
            col = col_of.get(var.name)
            assert col is not None, f"{var.name} 未出现在矩阵列中"
            hours[col] = h

    # 全覆盖核对：登记变量数与矩阵列数一致（列序一致性已在 get_matrix 验证）
    assert n_registered == len(var_names), \
        f"登记变量 {n_registered} 个 != 矩阵列 {len(var_names)} 列"
    return hours


# ─────────────────────────────────────────────────────────────────────────────
# 截断窗口求解策略（模式 B）
# ─────────────────────────────────────────────────────────────────────────────

import time


class TruncWindowStrategy:
    """模式 B：截断时域分窗确定离散状态，再做全周期 LP。

    流程照 doc/matlab/synergy_hainan_30_quick_gurobi_trunc.m L1722-1928：
    全周期松弛 LP 出下界与起始解 → 检修阶段（仅 v_mt_coal 留整数，解后按 round 固定）
    → 滚动截断窗口定启停（[窗首-回看, 窗末+前瞻] 列可调，其余按当前解代入右端项，
    只含固定列的行删除；年度电量/检修义务类约束自动变剩余预算）
（第 1 次拿到可行解但间隙没到设定值时，同一子模型预算 ×3 再解一次，取间隙小的）
    → 固定全部整数后全周期 LP → 存在切负荷时 ±repair_radius 小时局部零切负荷修复
    → 备用缺口修正（缺口小时前后 ±repair_radius 的 0/1 放开、切负荷不得增加；先硬性清零、
    再成本比价，全周期 LP 目标下降才采用）
    → 全矩阵终检与对 LP 下界的 gap。与 MATLAB 的差异：无 z_th 分段重选（本项目 δ
    连续、无分段状态变量）、无累计启停计数列（无平移组机制）、无二次项/一般约束
    （2026-11-09 已 MILP 化），模型恒可截断。
    """

    def __init__(self, model: Model, window_hours: int = 72, step_hours: int = 48,
                 lookahead_hours: int = 72, back_hours: int = 24,
                 window_work: float = 120.0, window_gap: float = 0.015,
                 retry_factors: tuple = (1.0, 3.0), repair_radius: int = 12,
                 feasibility_tol: float = 1e-4, integrality_tol: float = 1e-5,
                 bin_dir: Optional[str] = None, maintenance_method: Optional[int] = None) -> None:
        """保存模型与参数（默认值即 MATLAB L55-66 口径）。

        Args:
            model (Model): 已建完的模型（Gurobi / COPT 后端，截断模式专用接口见 BaseSolver）。
            window_hours (int): 每窗整数决策小时数。
            step_hours (int): 每次确定的前段小时数。
            lookahead_hours (int): 前瞻小时数（连续可调、整数松弛）。
            back_hours (int): 回看小时数（已定小时的连续变量仍可调）。
            window_work (float): 每窗最低求解预算（Gurobi=work 单位，COPT=秒；
                按 LP 代价自适应放大）。
            window_gap (float): 窗口子模型允许的 MIPGap。
            retry_factors (tuple): 逐级预算倍数（2026-11-22 由 MATLAB 原版 (1,3,9) 精简：纯加时
                无一例救回过卡窗，末档机制自动带上"反悔上一窗 48h"才是对症药）；用尽后回退全周期模型。
            repair_radius (int): 切负荷局部修复半径（小时）。
            feasibility_tol (float): 矩阵可行性容差。
            integrality_tol (float): 整数列取整偏差容差。
            bin_dir (Optional[str]): 窗口子模型 COPT bin 的保存目录（仅 COPT 后端）；
                None 不保存。
            maintenance_method (Optional[int]): 检修 MILP 根松弛的 Gurobi 算法，None 用 src/config.py 的
                MAINTENANCE_METHOD（2 = 障碍法 + 节点对偶单纯形，1 = 对偶单纯形）；仅 Gurobi 生效。
                只作用于检修 MILP 这一步，解完恢复主模型原来的 Method。

        Returns:
            None
        """
        self.maintenance_method = MAINTENANCE_METHOD if maintenance_method is None else int(maintenance_method)
        assert 0 < step_hours <= window_hours
        assert lookahead_hours >= 0 and back_hours >= 0
        self.model = model
        self.window_hours = window_hours
        self.step_hours = step_hours
        self.lookahead_hours = lookahead_hours
        self.back_hours = back_hours
        self.window_work = window_work
        self.window_gap = window_gap
        self.retry_factors = tuple(retry_factors)
        self.repair_radius = repair_radius
        self.feasibility_tol = feasibility_tol
        self.integrality_tol = integrality_tol
        self.bin_dir = bin_dir
        # 阶段耗时（秒）与最终成本：run() 各阶段填，供 run_full 写 meta.json
        self.stage_times: dict = {}
        self.final_cost = None

    # ── 工具：可行性核对 / 子模型 / 子模型求解 ──

    def _feasible(self, A, rhs, sense, lb, ub, x) -> bool:
        """矩阵级可行性核对（MATLAB quick_matrix_feasible L2137 口径）。

        Args:
            A: 约束矩阵；rhs: 右端项；sense: '<'/'>'/'=' 数组；lb/ub: 变量界；x: 待核对解。

        Returns:
            bool: 是否在容差内可行。
        """
        r = A @ x - rhs
        return bool((x >= lb - self.feasibility_tol).all() and (x <= ub + self.feasibility_tol).all()
                    and np.abs(r[sense == "="]).max(initial=0) <= self.feasibility_tol
                    and r[sense == "<"].max(initial=0) <= self.feasibility_tol
                    and r[sense == ">"].min(initial=0) >= -self.feasibility_tol)

    def _integrality_ok(self, x, mask) -> bool:
        """整数列取整偏差核对（MATLAB L1795 口径）。

        Args:
            x (np.ndarray): 全周期解。
            mask (np.ndarray): 整数列掩码。

        Returns:
            bool: 是否全部贴近整数。
        """
        return bool(np.abs(x[mask] - np.round(x[mask])).max(initial=0) < self.integrality_tol)

    def _submodel(self, A, rhs, sense, obj, lb, ub, vt, x0, free):
        """截断子模型（MATLAB quick_submodel L2098 简化版：本项目无平移组）。

        固定列按 x0 代入右端项；只含固定列的行由当前解满足而删除。

        Args:
            A/rhs/sense/obj/lb/ub/vt: 窗口视图（已含固定界与松弛类型）。
            x0 (np.ndarray): 当前全周期解（固定列取值来源）。
            free (np.ndarray): 可调列掩码。

        Returns:
            dict: 子模型各分量（A/rhs/sense/obj/lb/ub/vt/start，均为自由列子集）。
        """
        if free.all():
            return {"A": A, "rhs": rhs, "sense": sense, "obj": obj,
                    "lb": lb, "ub": ub, "vt": vt, "start": x0}
        x_fixed = np.where(free, 0.0, x0)
        fixed_part = A @ x_fixed
        A_free = A[:, free].tocsr()
        keep = np.diff(A_free.indptr) > 0  # 有自由列系数的行
        return {"A": A_free[keep], "rhs": rhs[keep] - fixed_part[keep], "sense": sense[keep],
                "obj": obj[free], "lb": lb[free], "ub": ub[free], "vt": vt[free],
                "start": x0[free]}

    # ── 主流程 ──

    def run(self) -> dict:
        """执行模式 B 全流程，返回最终解与统计。

        Returns:
            dict: {"x": 全周期解, "objval": 最终目标值, "lower_bound": LP 下界,
                   "gap_bound": 对下界相对 gap, "window_stats": 每窗统计行列表,
                   "repair_applied": 是否触发并接受零切负荷修复,
                   "reserve_repair_applied": 是否采用备用缺口修正,
                   "reserve_short_hours_before"/"reserve_short_hours_after": 修正前/后热、冷备用缺口小时数 [热, 冷]}
        """
        model = self.model
        mt = model.get_matrix()
        names = mt["var_names"]
        n = len(names)
        A = mt["A"].tocsr()
        rhs, sense = mt["rhs"], mt["sense"]
        obj = mt["obj"]
        lb, ub, vt = mt["lb"].copy(), mt["ub"].copy(), mt["vtype"].copy()  # 快照，后续就地改
        hours = build_column_hours(model, names)
        T = int(hours.max()) + 1
        is_int = np.isin(vt, ["B", "I"])
        assert (hours[is_int] >= 0).all(), "存在未映射小时的整数变量（MATLAB L1676 同款断言）"

        # 列号工具：按组名取列、按列序取 Var 对象（真模型批量设界用）。
        # Var 对象按矩阵列名查表对齐——不依赖 _vars 迭代序（同名组交错创建时
        # 迭代序 ≠ 求解器列序，如 load.py 的 P_dr_cut/z_dr_cut 逐家企业交替建组）
        col_of = {nm: i for i, nm in enumerate(names)}
        var_by_name = {v.name: v for entry in model._vars.values()
                       for v in (entry.values() if isinstance(entry, dict) else [entry])}
        assert len(var_by_name) == len(names) == n, "变量名重复或登记缺失，批量设界不可用"
        column_vars = [var_by_name[nm] for nm in names]
        int_vars = [column_vars[i] for i in np.flatnonzero(is_int)]

        def cols_of(group: str) -> np.ndarray:
            entry = model.get_var(group)
            vals = entry.values() if isinstance(entry, dict) else [entry]
            return np.array(sorted(col_of[v.name] for v in vals))

        mt_cols = cols_of("v_mt_coal") if "v_mt_coal" in model._vars else np.array([], dtype=int)

        x, next_first, stats, lower, lp_work = None, 0, [], None, 0.0
        fixed_m = np.array([])

        # 2026-11-22 临时检查点（COPT 8760 难窗迭代用；不设环境变量即零影响）：
        # PSOPT_TRUNC_CKPT=<路径> 存在即载入，跳过阶段 1/2 与已过窗口直接续跑；
        # 阶段 2 结束后与每窗接受后覆盖存档（x/fixed_m/next_first/stats/lower/lp_work/stage_times）
        ckpt = os.environ.get("PSOPT_TRUNC_CKPT")

        def ckpt_save():
            if not ckpt:
                return
            np.savez_compressed(ckpt, x=x, fixed_m=fixed_m, next_first=next_first,
                                lower=lower, lp_work=lp_work,
                                stats=np.array(stats, dtype=float),
                                stage_times=np.array(self.stage_times, dtype=object))
            print(f"[trunc] 检查点已存（next_first={next_first}）。")

        if ckpt and os.path.exists(ckpt):
            d = np.load(ckpt, allow_pickle=True)
            if d["x"].shape != (n,):
                raise RuntimeError(f"检查点变量数 {d['x'].shape[0]} != 当前模型 {n}，请删检查点换路径")
            x = d["x"]
            next_first, lower, lp_work = int(d["next_first"]), float(d["lower"]), float(d["lp_work"])
            stats = [list(r) for r in d["stats"]]
            self.stage_times.update(d["stage_times"].item())
            fixed_m = d["fixed_m"]
            if fixed_m.size:
                lb[mt_cols], ub[mt_cols] = fixed_m, fixed_m
            # 模型状态对齐新鲜流程的阶段 2 末尾（全松弛 + 检修列回 B），供阶段 3 起使用
            model.relax_integers()
            if mt_cols.size:
                model.set_vtype_bulk([column_vars[c] for c in mt_cols], ["B"] * mt_cols.size)
            print(f"[trunc] 检查点载入：next_first={next_first}，跳过阶段 1/2 与已过窗口。")
        else:
            # ── 阶段 1：全周期松弛 LP 出下界与起始解（L1722-1736）──
            t0 = time.time()
            model.relax_integers()
            if isinstance(model.solver, GurobiAdapter):
                # 2026-12-21 按对方包改：先去掉含 MT_count_coal 的检修耦合行，障碍法不做交叉解松弛 LP
                # （对方 quickLPRelaxMaintenance=true、quickLPMethod=2、quickLPCrossover=false、
                # quickLPRelaxWorkScale=3）。只在这一步临时不看检修行，阶段 2 起仍用完整模型；
                # 少几行约束，下界只会更低。缺电算例全年模型带检修行解不完，对方靠这两条跑通
                cnt_cols = cols_of("MT_count_coal") if "MT_count_coal" in model._vars else np.array([], dtype=int)
                keep = np.ones(A.shape[0], dtype=bool)
                if cnt_cols.size:
                    keep = np.diff(A[:, cnt_cols].indptr) == 0  # 不含 MT_count_coal 的行（对方 mtRows=any(A(:,maintenanceCountCols),2)）
                print(f"[trunc] 阶段 1 去掉检修行约束 {int((~keep).sum())} / {A.shape[0]} 行。", flush=True)
                x_lp, _, st = model.solver.solve_submatrix(
                    {"A": A[keep], "rhs": rhs[keep], "sense": sense[keep], "obj": obj,
                     "lb": lb, "ub": ub, "vt": np.full(n, "C"), "start": np.zeros(n)},
                    1e35, self.window_gap, "阶段1", options={"Method": 2, "Crossover": 0})
                if x_lp is None:
                    raise RuntimeError(f"全周期松弛 LP 状态 {st}，模式 B 无法开始（查求解日志）")
                lower = float(obj @ x_lp + mt["obj_offset"])  # 子模型函数不返回目标值，自己乘一遍加常数项
                x = x_lp
                lp_work = model.solver.last_sub_work * 3.0  # 去掉行后 LP 变快，按对方系数折回原量级
            else:
                st = model.solve()  # LP 不指定 Method（≥4320h 时入口层已设 Method=1/Threads=8；小算例让 Gurobi 自选，障碍法在 8760h 全模型上内存/耗时不可控）
                if st != "OPTIMAL":
                    raise RuntimeError(f"全周期松弛 LP 状态 {st}，模式 B 无法开始（查求解日志）")
                lower = model.get_objval()
                x = model.get_solution()
                lp_work = model.solver.get_work()  # Gurobi=work 单位，COPT=秒
            self.stage_times["阶段1_LP下界"] = round(time.time() - t0, 1)
            print(f"[trunc] LP 下界 {lower:.2f}（预算基准 {lp_work:.1f}）。")

            # ── 阶段 2：检修阶段，仅 v_mt_coal 留整数，解后按 round 固定（L1737-1753）──
            if mt_cols.size:
                t0 = time.time()
                model.set_vtype_bulk([column_vars[c] for c in mt_cols], ["B"] * mt_cols.size)
                # 系数 10：原 4 倍 → 6 倍（2026-12-23，天河算例实测需要 lp_work 的 4.9 倍）→ 10 倍（2026-12-24，
                # 海南真实算例根松弛 2412 工作量、全程 3308 = lp_work 的 7.6 倍，6 倍不够；10 倍留 32% 余量）。
                # 只改检修 MILP，窗口预算（下方）仍是 4 倍。
                mt_opts = {"WorkLimit": max(360.0, 10.0 * lp_work), "MIPGap": self.window_gap,
                           "MIPFocus": 1, "Heuristics": 0.2, "DualReductions": 0}
                # 检修 MILP 根松弛算法由 maintenance_method 定（默认 src/config.py 的 MAINTENANCE_METHOD=2 障碍法，
                # 节点仍用对偶单纯形）：对偶单纯形（1）在缺电算例上根松弛解不完，2026-12-22 实测。
                # 只作用于这一步，解完恢复原 Method（固定状态 LP / 修正 LP 仍按入口的设置）
                mt_prev_method = None
                if isinstance(model.solver, GurobiAdapter):
                    mt_prev_method = model.solver.get_param("Method")
                    mt_opts["Method"] = self.maintenance_method
                    if self.maintenance_method == 2:
                        mt_opts["NodeMethod"] = 1
                st = model.solve(mt_opts)
                if mt_prev_method is not None:
                    model.solver.set_param("Method", mt_prev_method)
                if not model.solver.has_solution():
                    raise RuntimeError(f"煤电检修安排阶段未获可行解（{st}），不采用无检修替代结果")
                xm = model.get_solution()
                if not (self._feasible(A, rhs, sense, lb, ub, xm) and self._integrality_ok(xm, mt_cols)):
                    raise RuntimeError("检修阶段解未过全矩阵可行性或整数性核对")
                x = xm
                self.stage_times["阶段2_检修MIP"] = round(time.time() - t0, 1)
                print(f"[trunc] 检修安排已定（{int(np.round(x[mt_cols]).sum())} 台开工，状态 {st}）。")
                fixed_m = np.round(x[mt_cols])
                lb[mt_cols], ub[mt_cols] = fixed_m, fixed_m  # 快照固定，各窗与最终 LP 均沿用
            ckpt_save()

        # ── 预算自适应（L1754-1759）与窗口循环（L1762-1829）──
        sub_share = min(1.0, (self.back_hours + self.window_hours + self.lookahead_hours) / T)
        full_work = max(self.window_work, 4.0 * lp_work)
        win_work = max(self.window_work, 4.0 * lp_work * sub_share)
        print(f"[trunc] 窗口基础预算 {win_work:.1f}（Gurobi=work/COPT=秒，全周期回退 {full_work:.1f}）。")

        n_attempt = len(self.retry_factors) + 1  # 各档预算之后再回退一次全周期模型
        t_loop = time.time()  # 整个窗口循环的计时起点（t0 在每档尝试前重置）
        t0 = t_loop
        while next_first < T:
            first = next_first
            last = min(T - 1, first + self.window_hours - 1)
            accepted, last_status = False, "?"
            for attempt in range(1, n_attempt + 1):
                use_full = attempt > len(self.retry_factors)
                factor = self.retry_factors[min(attempt, len(self.retry_factors)) - 1]
                repair_first = first
                if attempt >= len(self.retry_factors):  # 末档起释放上一执行段（L1769）
                    repair_first = max(0, first - self.step_hours)
                fixed_mask = is_int & (hours < repair_first)
                future_mask = is_int & (hours > last)
                x0 = x.copy()
                x0[fixed_mask] = np.round(x0[fixed_mask])
                lb_w, ub_w, vt_w = lb.copy(), ub.copy(), vt.copy()
                lb_w[fixed_mask], ub_w[fixed_mask] = x0[fixed_mask], x0[fixed_mask]
                vt_w[fixed_mask | future_mask] = "C"
                if use_full:
                    free, budget = np.ones(n, dtype=bool), full_work * factor
                else:
                    lo = max(0, repair_first - self.back_hours)
                    hi = min(T - 1, last + self.lookahead_hours)
                    free, budget = (hours < 0) | ((hours >= lo) & (hours <= hi)), win_work * factor
                t0 = time.time()
                sub = self._submodel(A, rhs, sense, obj, lb_w, ub_w, vt_w, x0, free)
                # 子模型存档（仅 COPT）：窗口档与回退档写同一文件（回退覆盖窗口），全周期回退档不存
                win = f"win{first}-{last}"
                bin_path = os.path.join(self.bin_dir, f"{win}.bin") if self.bin_dir and not use_full else None
                best, retried = None, False  # best=(解, gap, 状态)
                # 全周期回退档根松弛改用障碍法 + 交叉（2026-12-24 定）：对偶单纯形在海南真实算例的
                # 回退子模型上停滞（181 万次迭代、2438 工作量仍没解完根松弛 LP），同一子模型障碍法 198 工作量解完。
                # 其余窗口子模型仍是对偶单纯形（solve_submatrix 的默认 Method=1）。
                sub_opts = {"Method": 2} if use_full else None
                while True:
                    xs, gap, last_status = model.solver.solve_submatrix(
                        sub, budget * (3 if retried else 1), self.window_gap,
                        f"{win}#{attempt}" + ("r" if retried else ""), bin_path, sub_opts)
                    if xs is None or not np.isfinite(xs).all():
                        break
                    x_new = x0.copy()
                    x_new[free] = xs
                    active = is_int & (hours >= 0) & (hours <= last)
                    if not (self._feasible(A, rhs, sense, lb_w, ub_w, x_new)
                            and self._integrality_ok(x_new, active)):
                        break
                    if best is not None:  # 重试这一次：间隙更小才换
                        if not (gap is not None and gap < best[1]):
                            print(f"[trunc] 窗口 {first}-{last}h 重试后间隙 {gap} 没有更小，采用重试前的解。")
                            break
                        best = (x_new, gap, last_status)
                        break
                    best = (x_new, gap, last_status)
                    # 间隙没到说明是预算先用完才停的：同一子模型预算 ×3 再解一次（L1976-1990）
                    if attempt > 1 or gap is None or gap <= self.window_gap * (1 + 1e-6):
                        break
                    print(f"[trunc] 窗口 {first}-{last}h 间隙 {gap} 高于设定 {self.window_gap}，放大预算重试。")
                    retried = True
                if best is not None:
                    x, gap, last_status = best
                    accepted = True
                    stats.append([first, last, repair_first,
                                  int((is_int & ~fixed_mask & ~future_mask).sum()),
                                  time.time() - t0, gap if gap is not None else float("nan"),
                                  sub["A"].shape[0], sub["A"].shape[1], int(use_full)])
                    print(f"[trunc] 窗口 {first}-{last}h 第 {attempt} 次接受："
                          f"{sub['A'].shape[0]} 行×{sub['A'].shape[1]} 列，"
                          f"{time.time() - t0:.1f}s，gap={gap}。")
                    break
                print(f"[trunc] 窗口 {first}-{last}h 第 {attempt} 次未获可接受解（{last_status}），继续恢复策略。")
            if accepted:
                next_first = first + self.step_hours
                if last == T - 1:
                    next_first = T
                ckpt_save()
            else:
                raise RuntimeError(f"窗口 {first}-{last}h 各档预算未获可接受解")

        # ── 阶段 3：固定全部整数后的全周期 LP（L1860-1868）──
        self.stage_times["窗口循环"] = round(time.time() - t_loop, 1)
        t0 = time.time()
        # 阶段 3 起主模型只解固定整数后的全周期 LP（修复、修正后同样）：Gurobi 改用障碍法 + 交叉（同 MATLAB
        # lpParams Method=quickLPMethod=2），不用入口为控内存设的对偶单纯形（2026-12-23 定，MATLAB 亦为此设置）
        if isinstance(model.solver, GurobiAdapter):
            model.solver.set_param("Method", 2)
        xr = np.round(x)
        model.set_bounds_bulk(int_vars, xr[is_int], xr[is_int])
        model.relax_integers()
        st = model.solve()  # Gurobi：上面设的 Method=2（障碍法 + 交叉）；COPT 不设，沿用适配器默认
        if st != "OPTIMAL":
            raise RuntimeError(f"固定状态全周期 LP 状态 {st}")
        x_final, final_obj = model.get_solution(), model.get_objval()
        self.stage_times["阶段3_固定LP"] = round(time.time() - t0, 1)
        print(f"[trunc] 固定状态 LP 目标值 {final_obj:.2f}。")

        # ── 阶段 4：切负荷局部零失负荷修复（L1869-1924）──
        t0 = time.time()
        repair_applied = False
        shed_cols = cols_of("P_shed")
        shed_hours = np.unique(hours[shed_cols][x_final[shed_cols] > 1e-4])
        if shed_hours.size:
            print(f"[trunc] 固定解存在切负荷 {shed_hours.size}h，尝试局部零失负荷修复。")
            repair_h = np.zeros(T, dtype=bool)
            near_h = np.zeros(T, dtype=bool)
            for t in shed_hours:
                repair_h[max(0, t - self.repair_radius):min(T, t + self.repair_radius + 1)] = True
                near_h[max(0, t - self.repair_radius - self.back_hours):
                       min(T, t + self.repair_radius + self.lookahead_hours + 1)] = True
            free_int = is_int & (hours >= 0)
            free_int[free_int] &= repair_h[hours[free_int]]
            lb_r, ub_r, vt_r = lb.copy(), ub.copy(), vt.copy()
            lb_r[is_int], ub_r[is_int] = np.round(x_final[is_int]), np.round(x_final[is_int])
            vt_r[is_int] = "C"
            lb_r[free_int], ub_r[free_int], vt_r[free_int] = lb[free_int], ub[free_int], vt[free_int]
            ub_r[shed_cols] = 0.0
            free = hours < 0
            free[hours >= 0] = near_h[hours[hours >= 0]]
            sub = self._submodel(A, rhs, sense, obj, lb_r, ub_r, vt_r, x_final, free)
            xs, _, rst = model.solver.solve_submatrix(sub, 2.0 * win_work, self.window_gap, "repair")
            if xs is not None and np.isfinite(xs).all():
                x_new = x_final.copy()
                x_new[free] = xs
                xn = np.round(x_new)
                model.set_bounds_bulk(int_vars, xn[is_int], xn[is_int])
                model.set_bounds_bulk([column_vars[c] for c in shed_cols],
                                      lb[shed_cols], np.zeros(shed_cols.size))
                st = model.solve()  # LP 的 Method 沿用阶段 3 的设置
                if st == "OPTIMAL":
                    x_final, final_obj, repair_applied = model.get_solution(), model.get_objval(), True
                    print(f"[trunc] 修复后 LP 目标值 {final_obj:.2f}。")
                else:
                    model.set_bounds_bulk([column_vars[c] for c in shed_cols],
                                          lb[shed_cols], ub[shed_cols])  # 撤修复上界，重解恢复 X 属性
                    model.solve()  # LP 的 Method 沿用阶段 3 的设置
                    print(f"[trunc] 修复后 LP 状态 {st}，保留修复前结果。")
            else:
                print(f"[trunc] 局部零失负荷修正未成功（{rst}），快速结果仍有失负荷，需扩大窗口或用模式 A 核查。")

        # ── 阶段 4 续：备用缺口修正（优先级低于切负荷；对方 12 月版 L2119-2203）──
        # 缺口小时前后 ±repair_radius 的 0/1 放开，切负荷上界锁成不高于当前值；先硬性清零、
        # 再成本比价；每种模式解完固定 0/1 重解全周期 LP，目标比修正前低才采用。
        empty = np.array([], dtype=int)
        hot_c = cols_of("R_hot_shortage") if "R_hot_shortage" in model._vars else empty
        cold_c = cols_of("R_cold_shortage") if "R_cold_shortage" in model._vars else empty
        short_c = np.concatenate((hot_c, cold_c))
        reserve_h = np.unique(hours[short_c][x_final[short_c] > 1e-4])
        hours_before = [int(np.unique(hours[c][x_final[c] > 1e-4]).size) for c in (hot_c, cold_c)]
        reserve_applied, restore = False, False
        if reserve_h.size:
            repair_h = np.zeros(T, dtype=bool)
            near_h = np.zeros(T, dtype=bool)
            for t in reserve_h:
                repair_h[max(0, t - self.repair_radius):min(T, t + self.repair_radius + 1)] = True
                near_h[max(0, t - self.repair_radius - self.back_hours):
                       min(T, t + self.repair_radius + self.lookahead_hours + 1)] = True
            shed_h = np.zeros(T, dtype=bool)
            shed_h[np.unique(hours[shed_cols][x_final[shed_cols] > 1e-4])] = True
            in_region = repair_h[hours[short_c]] & ~shed_h[hours[short_c]]  # 有切负荷的小时备用无法清零
            force_c = short_c[in_region & (x_final[short_c] > 1e-4)]  # 确有缺口且可尝试清零的量
            on_c = np.concatenate((cols_of("u_coal"), cols_of("u_gas")))
            on_c = on_c[x_final[on_c] > 0.5]  # 清零步只允许增开：当前开机的煤电、气电保持开机
            shed_cap = np.maximum(x_final[shed_cols], 0.0) + 1e-6  # 切负荷不得高于当前值
            shed_vars = [column_vars[c] for c in shed_cols]
            lb_r, ub_r, vt_r = lb.copy(), ub.copy(), vt.copy()
            lb_r[is_int], ub_r[is_int] = np.round(x_final[is_int]), np.round(x_final[is_int])
            vt_r[is_int] = "C"
            free_int = is_int & (hours >= 0)
            free_int[free_int] &= repair_h[hours[free_int]]
            lb_r[free_int], ub_r[free_int], vt_r[free_int] = lb[free_int], ub[free_int], vt[free_int]
            ub_r[shed_cols] = shed_cap
            free = hours < 0
            free[hours >= 0] = near_h[hours[hours >= 0]]
            for mode, name in ((1, "硬性清零"), (2, "成本比价")):
                if reserve_applied or (mode == 1 and not force_c.size):
                    continue
                lb_m, ub_m = lb_r.copy(), ub_r.copy()
                if mode == 1:
                    ub_m[force_c] = 0.0
                    lb_m[on_c], ub_m[on_c] = 1.0, 1.0
                sub = self._submodel(A, rhs, sense, obj, lb_m, ub_m, vt_r, x_final, free)
                # 比价模式：备用罚金远小于局部成本的 1.5%，间隙须收紧
                # 预算 6 倍窗口预算（2026-12-23 定，MATLAB 同改；原 2 倍）：硬性清零只许增开机组，
                # 旧版基准算例实测需要 273 工作量，2 倍窗口预算（约 240）不够。切负荷修复仍是 2 倍
                xs, _, rst = model.solver.solve_submatrix(
                    sub, 6.0 * win_work, self.window_gap if mode == 1 else 1e-4, f"reserve#{mode}")
                if xs is None or not np.isfinite(xs).all():
                    print(f"[trunc] 备用修正（{name}）的局部模型无可行解（{rst}）。")
                    continue
                x_new = x_final.copy()
                x_new[free] = xs
                xn = np.round(x_new)
                model.set_bounds_bulk(int_vars, xn[is_int], xn[is_int])
                model.set_bounds_bulk(shed_vars, lb[shed_cols], shed_cap)
                restore = True
                st = model.solve()  # LP 的 Method 沿用阶段 3 的设置
                if st == "OPTIMAL" and model.get_objval() < final_obj - 1e-6 * abs(final_obj):
                    print(f"[trunc] 备用修正（{name}）：目标 {final_obj:.8g} → {model.get_objval():.8g}。")
                    x_final, final_obj = model.get_solution(), model.get_objval()
                    reserve_applied, restore = True, False
                else:
                    print(f"[trunc] 备用修正（{name}）未带来目标下降（状态 {st}）。")
            if restore:  # 最后一轮 LP 的解没采用：模型里的界恢复成保留的解、重解，保证导出的就是它
                xr = np.round(x_final)
                model.set_bounds_bulk(int_vars, xr[is_int], xr[is_int])
                model.set_bounds_bulk(shed_vars, lb[shed_cols], shed_cap)
                st = model.solve()  # LP 的 Method 沿用阶段 3 的设置
                if st != "OPTIMAL":
                    raise RuntimeError(f"备用修正后恢复原解的全周期 LP 状态 {st}")

        # ── 阶段 5：终检（残差 + 对 LP 下界 gap，L1925-1928）──
        self.stage_times["阶段4_修复"] = round(time.time() - t0, 1)
        assert self._feasible(A, rhs, sense, lb, ub, x_final), "快速解未通过原模型约束检查"
        gap_bound = max(0.0, (final_obj - lower) / max(1.0, abs(final_obj)))
        self.final_cost = final_obj
        print(f"[trunc] 终检通过；gap_bound={gap_bound:.4%}（下界 {lower:.2f}）。")

        hours_after = [int(np.unique(hours[c][x_final[c] > 1e-4]).size) for c in (hot_c, cold_c)]
        if short_c.size:
            print(f"[trunc] 备用缺口小时数（热/冷）：修正前 {hours_before[0]}/{hours_before[1]}，"
                  f"修正后 {hours_after[0]}/{hours_after[1]}。")
        return {"x": x_final, "objval": final_obj, "lower_bound": lower,
                "gap_bound": gap_bound, "window_stats": stats,
                "repair_applied": repair_applied, "reserve_repair_applied": reserve_applied,
                "reserve_short_hours_before": hours_before,
                "reserve_short_hours_after": hours_after}
