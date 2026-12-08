# 诊断：trunc 8760 窗口 1776-1847h 三次无解、全周期回退 OOM 的根因
# 复刻 trunc_strategy.run() 阶段 1/2（同参数），然后单独剖析该窗口：
#   ① 按原样重构 attempt-1 子模型，给足预算（3600s）看能否出可行解
#   ② LP 松弛变体：窗口内整数全放松——若 LP 都不可行即真冲突
#   ③ 不固定阶段 2 检修 m 的 LP 松弛变体——分辨冲突来自检修安排还是别处
#   ④ 导出阶段 2 检修计划与 u_coal 边界取值，供人工核对
# 用法：python scripts/diag_win1776.py   （COPT，约 3 小时，全程写 output/diag_win1776/）
import os
import re
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.run_full import build_full_model
from src.simulation.trunc_strategy import TruncWindowStrategy, build_column_hours

OUT = os.path.join("output", "diag_win1776")
os.makedirs(OUT, exist_ok=True)

FIRST, LAST = 1776, 1847  # 供暖期结束边界窗（2030-03-15 起）

model, raw = build_full_model(8760, log_file=os.path.join(OUT, "diag.log"),
                              console_log=False, solver="copt")
strat = TruncWindowStrategy(model, window_hours=72, step_hours=48, lookahead_hours=72,
                            back_hours=24, window_gap=0.015, repair_radius=12)

mt = model.get_matrix()
names = mt["var_names"]
n = len(names)
A = mt["A"].tocsr()
rhs, sense, obj = mt["rhs"], mt["sense"], mt["obj"]
lb, ub, vt = mt["lb"].copy(), mt["ub"].copy(), mt["vtype"].copy()
hours = build_column_hours(model, names)
T = int(hours.max()) + 1
is_int = np.isin(vt, ["B", "I"])
col_of = {nm: i for i, nm in enumerate(names)}
var_by_name = {v.name: v for entry in model._vars.values()
               for v in (entry.values() if isinstance(entry, dict) else [entry])}
column_vars = [var_by_name[nm] for nm in names]


def cols_of(group):
    entry = model.get_var(group)
    vals = entry.values() if isinstance(entry, dict) else [entry]
    return np.array(sorted(col_of[v.name] for v in vals))


mt_cols = cols_of("v_mt_coal")

# ── 阶段 1：全周期 LP（同 run()）──
t0 = time.time()
model.relax_integers()
st = model.solve()
assert st == "OPTIMAL", f"LP 状态 {st}"
lower = model.get_objval()
x = model.get_solution()
lp_work = model.solver.get_work()
print(f"[diag] 阶段1 LP {lower:.2f}，耗时 {lp_work:.1f}s", flush=True)

# ── 阶段 2：检修 MIP（同 run() 同参数）──
model.set_vtype_bulk([column_vars[c] for c in mt_cols], ["B"] * mt_cols.size)
st = model.solve({"WorkLimit": max(360.0, 4.0 * lp_work), "MIPGap": 0.015,
                  "MIPFocus": 1, "Heuristics": 0.2, "DualReductions": 0})
print(f"[diag] 阶段2 状态 {st}，has_solution={model.solver.has_solution()}", flush=True)
xm = model.get_solution()
ok = strat._feasible(A, rhs, sense, lb, ub, xm) and strat._integrality_ok(xm, mt_cols)
print(f"[diag] 阶段2 解可行/整数核对：{ok}", flush=True)
x = xm
fixed_m = np.round(x[mt_cols])
lb[mt_cols], ub[mt_cols] = fixed_m, fixed_m

# ── ④ 导出阶段 2 检修计划（m=1 的列：名/小时）──
with open(os.path.join(OUT, "stage2_m_plan.txt"), "w", encoding="utf-8") as f:
    for c in mt_cols[np.flatnonzero(fixed_m > 0.5)]:
        f.write(f"{names[c]}\thour={hours[c]}\n")
print(f"[diag] 检修 m=1 共 {int(fixed_m.sum())} 列，明细 → stage2_m_plan.txt", flush=True)

# u_coal 边界取值（1700-1920h）
u_cols = cols_of("u_coal")
with open(os.path.join(OUT, "stage2_u_coal_1700_1920.txt"), "w", encoding="utf-8") as f:
    for c in u_cols:
        if 1700 <= hours[c] <= 1920:
            f.write(f"{names[c]}\thour={hours[c]}\tx={x[c]:.3f}\n")
print("[diag] u_coal 边界取值 → stage2_u_coal_1700_1920.txt", flush=True)


def window_submodel(m_fixed: bool, relax_int: bool):
    """按 run() attempt-1 参数构建 1776-1847h 窗口子模型。

    Args:
        m_fixed (bool): 是否沿用阶段 2 固定的检修 m 边界。
        relax_int (bool): True 时窗口内整数列全放松为连续（LP 可行性测试）。
    """
    repair_first = FIRST
    fixed_mask = is_int & (hours < repair_first)
    future_mask = is_int & (hours > LAST)
    x0 = x.copy()
    x0[fixed_mask] = np.round(x0[fixed_mask])
    lb_w, ub_w, vt_w = lb.copy(), ub.copy(), vt.copy()
    if not m_fixed:
        lb_w[mt_cols], ub_w[mt_cols] = mt["lb"][mt_cols], mt["ub"][mt_cols]
    lb_w[fixed_mask], ub_w[fixed_mask] = x0[fixed_mask], x0[fixed_mask]
    vt_w[fixed_mask | future_mask] = "C"
    if relax_int:
        vt_w[:] = "C"
    lo = max(0, repair_first - strat.back_hours)
    hi = min(T - 1, LAST + strat.lookahead_hours)
    free = (hours < 0) | ((hours >= lo) & (hours <= hi))
    return strat._submodel(A, rhs, sense, obj, lb_w, ub_w, vt_w, x0, free), free


def write_lp(sub, path):
    """把子模型写成 LP 文件（复用 COPT loadMatrix 口径，失败不影响主流程）。"""
    try:
        import coptpy
        m = model.solver.env.createModel("dump")
        r = sub["rhs"].astype(float)
        row_lb = np.where(sub["sense"] == ">", r, -coptpy.COPT.INFINITY)
        row_ub = np.where(sub["sense"] == "<", r, coptpy.COPT.INFINITY)
        eq = sub["sense"] == "="
        row_lb[eq], row_ub[eq] = r[eq], r[eq]
        m.loadMatrix(sub["obj"], sub["A"].tocsc(), row_lb, row_ub,
                     sub["lb"], sub["ub"], vtype=sub["vt"])
        m.write(path)
        print(f"[diag] 子模型 LP 已写 {path}", flush=True)
    except Exception as exc:
        print(f"[diag] LP 写出失败（不影响诊断）：{exc}", flush=True)


# ── ② LP 松弛 + 检修固定的窗口可行性（秒级，先跑）──
sub_lp, _ = window_submodel(m_fixed=True, relax_int=True)
write_lp(sub_lp, os.path.join(OUT, "win1776_mfixed_lprelax.lp"))
xs, gap, status = model.solver.solve_submatrix(sub_lp, 900.0, 0.015, "diagLP_mfixed")
print(f"[diag] ② LP松弛+检修固定：status={status} "
      f"{'有解' if xs is not None else '无解'}", flush=True)

# ── ③ LP 松弛 + 检修放开 ──
sub_lp2, _ = window_submodel(m_fixed=False, relax_int=True)
xs2, _, status2 = model.solver.solve_submatrix(sub_lp2, 900.0, 0.015, "diagLP_mfree")
print(f"[diag] ③ LP松弛+检修放开：status={status2} "
      f"{'有解' if xs2 is not None else '无解'}", flush=True)

# ── ① 原样 attempt-1（MIP，给足 3600s）──
sub, _ = window_submodel(m_fixed=True, relax_int=False)
write_lp(sub, os.path.join(OUT, "win1776_mfixed_mip.lp"))
t0 = time.time()
xs3, gap3, status3 = model.solver.solve_submatrix(sub, 3600.0, 0.015, "diagMIP")
print(f"[diag] ① 原样MIP(3600s)：status={status3} gap={gap3} "
      f"{'有可行解' if xs3 is not None else '无可行解'} 耗时{time.time()-t0:.0f}s", flush=True)

print("[diag] 完成。判定：② 无解=检修安排与固定过去真冲突；② 有解③ 无解=检修边界之外的"
      "整数性冲突；① 有解=原跑只是预算不够", flush=True)
