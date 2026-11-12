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
import numpy as np

from ..core.model import Model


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

import hashlib
import time
from pathlib import Path

import gurobipy as gp
from gurobipy import GRB


class TruncWindowStrategy:
    """模式 B：截断时域分窗确定离散状态，再做全周期 LP。

    流程照 doc/matlab/synergy_hainan_30_quick_gurobi_trunc.m L1722-1928：
    全周期松弛 LP 出下界与起始解 → 检修阶段（仅 v_mt_coal 留整数，解后按 round 固定）
    → 滚动截断窗口定启停（[窗首-回看, 窗末+前瞻] 列可调，其余按当前解代入右端项，
    只含固定列的行删除；年度电量/检修义务类约束自动变剩余预算）
    → 固定全部整数后全周期 LP → 存在切负荷时 ±repair_radius 小时局部零切负荷修复
    → 全矩阵终检与对 LP 下界的 gap。与 MATLAB 的差异：无 z_th 分段重选（本项目 δ
    连续、无分段状态变量）、无累计启停计数列（无平移组机制）、无二次项/一般约束
    （2026-11-09 已 MILP 化），模型恒可截断。
    """

    def __init__(self, model: Model, window_hours: int = 72, step_hours: int = 48,
                 lookahead_hours: int = 72, back_hours: int = 24,
                 window_work: float = 120.0, window_gap: float = 0.015,
                 retry_factors: tuple = (1.0, 3.0, 9.0), repair_radius: int = 12,
                 feasibility_tol: float = 1e-4, integrality_tol: float = 1e-5,
                 resume: bool = True, checkpoint_dir: str = "checkpoints") -> None:
        """保存模型与参数（默认值即 MATLAB L55-66 口径）。

        Args:
            model (Model): 已建完的模型（Gurobi 后端）。
            window_hours (int): 每窗整数决策小时数。
            step_hours (int): 每次确定的前段小时数。
            lookahead_hours (int): 前瞻小时数（连续可调、整数松弛）。
            back_hours (int): 回看小时数（已定小时的连续变量仍可调）。
            window_work (float): 每窗最低工作量（work 单位，按 LP 工作量自适应放大）。
            window_gap (float): 窗口子模型允许的 MIPGap。
            retry_factors (tuple): 逐级预算倍数；用尽后释放上一段再回退全周期模型。
            repair_radius (int): 切负荷局部修复半径（小时）。
            feasibility_tol (float): 矩阵可行性容差。
            integrality_tol (float): 整数列取整偏差容差。
            resume (bool): 断点匹配时自动续算。
            checkpoint_dir (str): 断点目录。

        Returns:
            None
        """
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
        self.resume = resume
        self.checkpoint_dir = checkpoint_dir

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

    def _solve_gp(self, sub, budget: float, tag: str):
        """建 gurobipy 子模型并求解（参数照 MATLAB quickParams L1691-1693）。

        Args:
            sub (dict): _submodel 输出。
            budget (float): WorkLimit 预算（work 单位）。
            tag (str): 模型名（日志定位用）。

        Returns:
            tuple: (自由列取值 ndarray 或 None, mipgap 或 None, 状态字符串)。
        """
        m = gp.Model(f"trunc_{tag}")
        m.setParam("OutputFlag", 0)
        m.setParam("WorkLimit", float(budget))
        m.setParam("MIPGap", self.window_gap)
        m.setParam("MIPFocus", 1)
        m.setParam("Heuristics", 0.2)
        m.setParam("DualReductions", 0)
        y = m.addMVar(int(sub["lb"].size), lb=sub["lb"], ub=sub["ub"])
        int_cols = np.isin(sub["vt"], ["B", "I"])
        if int_cols.any():
            m.setAttr("VType", y[int_cols].tolist(), ["B"] * int(int_cols.sum()))
        m.setObjective(sub["obj"] @ y, GRB.MINIMIZE)
        m.addMConstr(sub["A"], y, sub["sense"], sub["rhs"])
        y.Start = sub["start"]
        m.optimize()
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

    # ── 主流程 ──

    def run(self) -> dict:
        """执行模式 B 全流程，返回最终解与统计。

        Returns:
            dict: {"x": 全周期解, "objval": 最终目标值, "lower_bound": LP 下界,
                   "gap_bound": 对下界相对 gap, "window_stats": 每窗统计行列表,
                   "repair_applied": 是否触发并接受零切负荷修复, "checkpoint": 断点路径}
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

        # 断点签名：模型结构 + 数据 + 参数；不匹配则从头算（MATLAB L1694-1721 口径）
        h = hashlib.md5()
        for nm in names:
            h.update(nm.encode())
        h.update(str((T, self.window_hours, self.step_hours, self.lookahead_hours,
                      self.back_hours, self.window_work, self.window_gap,
                      self.repair_radius)).encode())
        h.update(str(A.shape).encode() + str(A.nnz).encode())
        h.update(obj.tobytes() + rhs.tobytes())
        signature = h.hexdigest()
        ckpt = Path(self.checkpoint_dir) / f"trunc_{T}h.npz"

        resumed, x, next_first, stats, lower, lp_work = False, None, 0, [], None, 0.0
        if self.resume and ckpt.exists():
            # npz 读完全关句柄：NpzFile 不关闭会锁住断点文件，导致
            # save_ckpt 覆盖同一文件时 Windows 报 WinError 5
            with np.load(ckpt) as cp:
                if str(cp["sig"]) == signature:
                    x, next_first = cp["x"], int(cp["next_first"])
                    stats = [list(r) for r in cp["stats"]]
                    lower, lp_work = float(cp["lower_bound"]), float(cp["lp_work"])
                    resumed = True
                    print(f"[trunc] 断点匹配，从第 {next_first}h 继续；已有 {len(stats)} 个窗口。")

        # ── 阶段 1：全周期松弛 LP 出下界与起始解（L1722-1736）──
        if not resumed:
            model.relax_integers()
            st = model.solve()  # LP 不指定 Method（≥4320h 时 run_full 层已设 Method=1/Threads=1；小算例让 Gurobi 自选，障碍法在 8760h 全模型上内存/耗时不可控）
            if st != "OPTIMAL":
                raise RuntimeError(f"全周期松弛 LP 状态 {st}，模式 B 无法开始（查求解日志）")
            lower = model.get_objval()
            x = model.get_solution()
            lp_work = float(model.solver.model.Work)
            print(f"[trunc] LP 下界 {lower:.2f}（工作量 {lp_work:.1f}）。")

        # ── 阶段 2：检修阶段，仅 v_mt_coal 留整数，解后按 round 固定（L1737-1753）──
        if mt_cols.size:
            if not resumed:
                model.set_vtype_bulk([column_vars[c] for c in mt_cols], ["B"] * mt_cols.size)
                st = model.solve({"WorkLimit": max(360.0, 4.0 * lp_work), "MIPGap": self.window_gap,
                                  "MIPFocus": 1, "Heuristics": 0.2, "DualReductions": 0})
                if model.solver.model.SolCount == 0:
                    raise RuntimeError(f"煤电检修安排阶段未获可行解（{st}），不采用无检修替代结果")
                xm = model.get_solution()
                if not (self._feasible(A, rhs, sense, lb, ub, xm) and self._integrality_ok(xm, mt_cols)):
                    raise RuntimeError("检修阶段解未过全矩阵可行性或整数性核对")
                x = xm
                print(f"[trunc] 检修安排已定（{int(np.round(x[mt_cols]).sum())} 台开工，状态 {st}）。")
            fixed_m = np.round(x[mt_cols])
            lb[mt_cols], ub[mt_cols] = fixed_m, fixed_m  # 快照固定，各窗与最终 LP 均沿用

        # ── 预算自适应（L1754-1759）与窗口循环（L1762-1829）──
        sub_share = min(1.0, (self.back_hours + self.window_hours + self.lookahead_hours) / T)
        full_work = max(self.window_work, 4.0 * lp_work)
        win_work = max(self.window_work, 4.0 * lp_work * sub_share)
        print(f"[trunc] 窗口基础预算 {win_work:.1f} work（全周期回退 {full_work:.1f}）。")

        def save_ckpt() -> None:
            ckpt.parent.mkdir(parents=True, exist_ok=True)
            tmp = ckpt.with_suffix(".pending.npz")
            np.savez(tmp, sig=signature, x=x, next_first=next_first,
                     stats=np.array(stats, dtype=float),
                     lower_bound=lower, lp_work=lp_work)
            tmp.replace(ckpt)

        n_attempt = len(self.retry_factors) + 1  # 各档预算之后再回退一次全周期模型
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
                xs, gap, last_status = self._solve_gp(sub, budget, f"win{first}-{last}#{attempt}")
                if xs is not None and np.isfinite(xs).all():
                    x_new = x0.copy()
                    x_new[free] = xs
                    active = is_int & (hours >= 0) & (hours <= last)
                    if self._feasible(A, rhs, sense, lb_w, ub_w, x_new) and self._integrality_ok(x_new, active):
                        x = x_new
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
                save_ckpt()
            else:
                save_ckpt()
                raise RuntimeError(f"窗口 {first}-{last}h 各档预算未获可接受解；断点已保存，重跑可续算：{ckpt}")

        # ── 阶段 3：固定全部整数后的全周期 LP（L1860-1868）──
        xr = np.round(x)
        model.set_bounds_bulk(int_vars, xr[is_int], xr[is_int])
        model.relax_integers()
        st = model.solve()  # LP 不指定 Method（≥4320h 时 run_full 层已设 Method=1/Threads=1；小算例让 Gurobi 自选，障碍法在 8760h 全模型上内存/耗时不可控）
        if st != "OPTIMAL":
            raise RuntimeError(f"固定状态全周期 LP 状态 {st}，窗口断点已保留")
        x_final, final_obj = model.get_solution(), model.get_objval()
        print(f"[trunc] 固定状态 LP 目标值 {final_obj:.2f}。")

        # ── 阶段 4：切负荷局部零失负荷修复（L1869-1924）──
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
            xs, _, rst = self._solve_gp(sub, 2.0 * win_work, "repair")
            if xs is not None and np.isfinite(xs).all():
                x_new = x_final.copy()
                x_new[free] = xs
                xn = np.round(x_new)
                model.set_bounds_bulk(int_vars, xn[is_int], xn[is_int])
                model.set_bounds_bulk([column_vars[c] for c in shed_cols],
                                      lb[shed_cols], np.zeros(shed_cols.size))
                st = model.solve()  # LP 不指定 Method（≥4320h 时 run_full 层已设 Method=1/Threads=1；小算例让 Gurobi 自选，障碍法在 8760h 全模型上内存/耗时不可控）
                if st == "OPTIMAL":
                    x_final, final_obj, repair_applied = model.get_solution(), model.get_objval(), True
                    print(f"[trunc] 修复后 LP 目标值 {final_obj:.2f}。")
                else:
                    model.set_bounds_bulk([column_vars[c] for c in shed_cols],
                                          lb[shed_cols], ub[shed_cols])  # 撤修复上界，重解恢复 X 属性
                    model.solve()  # LP 不指定 Method（≥4320h 时 run_full 层已设 Method=1/Threads=1；小算例让 Gurobi 自选，障碍法在 8760h 全模型上内存/耗时不可控）
                    print(f"[trunc] 修复后 LP 状态 {st}，保留修复前结果。")
            else:
                print(f"[trunc] 局部零失负荷修正未成功（{rst}），快速结果仍有失负荷，需扩大窗口或用模式 A 核查。")

        # ── 阶段 5：终检（残差 + 对 LP 下界 gap，L1925-1928）──
        assert self._feasible(A, rhs, sense, lb, ub, x_final), "快速解未通过原模型约束检查"
        gap_bound = max(0.0, (final_obj - lower) / max(1.0, abs(final_obj)))
        print(f"[trunc] 终检通过；gap_bound={gap_bound:.4%}（下界 {lower:.2f}）。")

        return {"x": x_final, "objval": final_obj, "lower_bound": lower,
                "gap_bound": gap_bound, "window_stats": stats,
                "repair_applied": repair_applied, "checkpoint": str(ckpt)}
