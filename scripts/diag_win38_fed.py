# 诊断 C：38 窗（1776-1847h）"喂 gurobi 可行解给 COPT"验证实验
# 从检查点恢复真实状态（37 窗接受后的 x），按 run() attempt-1 同口径构建子模型：
#   ① gurobi 解同一子模型——验证 gurobi 真能解这个窗 + 拿到可行整数解
#   ② 把 gurobi 解喂给 COPT 当 MIP start（整数列已整数，adapter 内 round 无损）
#      ——判定"COPT 缺起点"（A 方案成立）还是"有起点也跑不动"（走 B）
# 用法：python scripts/diag_win38_fed.py   （建模 14min 为主，全程写 output/diag_win1776/）
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.run_full import build_full_model
from src.simulation.trunc_strategy import TruncWindowStrategy, build_column_hours
from src.solver.gurobi_solver import GurobiAdapter

OUT = os.path.join("output", "diag_win1776")
os.makedirs(OUT, exist_ok=True)
CKPT = os.path.join("output", "copt8760_retry", "ckpt.npz")
FIRST, LAST = 1776, 1847

model, _ = build_full_model(8760, log_file=None, console_log=False, solver="copt")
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
mt_cols = np.array(sorted(col_of[v.name] for v in model.get_var("v_mt_coal").values())) \
    if "v_mt_coal" in model._vars else np.array([], dtype=int)

d = np.load(CKPT, allow_pickle=True)
assert d["x"].shape == (n,), "检查点与模型列数不符"
x = d["x"]
fixed_m = d["fixed_m"]
lb[mt_cols], ub[mt_cols] = fixed_m, fixed_m
print(f"[C] 检查点载入 next_first={int(d['next_first'])} stats={len(d['stats'])}", flush=True)

# attempt-1 子模型（与 run() 完全同口径）
fixed_mask = is_int & (hours < FIRST)
future_mask = is_int & (hours > LAST)
x0 = x.copy()
x0[fixed_mask] = np.round(x0[fixed_mask])
lb_w, ub_w, vt_w = lb.copy(), ub.copy(), vt.copy()
lb_w[fixed_mask], ub_w[fixed_mask] = x0[fixed_mask], x0[fixed_mask]
vt_w[fixed_mask | future_mask] = "C"
lo, hi = max(0, FIRST - strat.back_hours), min(T - 1, LAST + strat.lookahead_hours)
free = (hours < 0) | ((hours >= lo) & (hours <= hi))
sub = strat._submodel(A, rhs, sense, obj, lb_w, ub_w, vt_w, x0, free)
print(f"[C] 子模型 {sub['A'].shape[0]} 行×{sub['A'].shape[1]} 列"
      f"（自由整数列 {int(np.isin(sub['vt'], ['B', 'I']).sum())}）", flush=True)

# ① gurobi 解同一子模型（WorkLimit=work 单位，3600 work 约 1h 级上限）
gurobi = GurobiAdapter()
t0 = time.time()
xs_g, gap_g, st_g = gurobi.solve_submatrix(sub, 3600.0, 0.015, "win38_gurobi")
print(f"[C] ① gurobi：{st_g} gap={gap_g} {'有解' if xs_g is not None else '无解'} "
      f"{time.time() - t0:.0f}s", flush=True)
if xs_g is None:
    print("[C] gurobi 也解不出该子模型——窗口难假设需重审，停。", flush=True)
    sys.exit(0)

# 验收核对（run() 同款：全矩阵可行性 + 整数性）
x_new = x0.copy()
x_new[free] = xs_g
active = is_int & (hours >= 0) & (hours <= LAST)
ok = strat._feasible(A, rhs, sense, lb_w, ub_w, x_new) and strat._integrality_ok(x_new, active)
print(f"[C] ① gurobi 解过全矩阵可行性+整数核对：{ok}", flush=True)

# ② 喂给 COPT：start 换成 gurobi 解
sub_fed = dict(sub)
sub_fed["start"] = xs_g
t0 = time.time()
xs_c, gap_c, st_c = model.solver.solve_submatrix(sub_fed, 1800.0, 0.015, "win38_copt_fed")
print(f"[C] ② COPT 喂起点：{st_c} gap={gap_c} {'有解' if xs_c is not None else '无解'} "
      f"{time.time() - t0:.0f}s", flush=True)
if xs_c is not None:
    x_c = x0.copy()
    x_c[free] = xs_c
    ok_c = strat._feasible(A, rhs, sense, lb_w, ub_w, x_c) and strat._integrality_ok(x_c, active)
    print(f"[C] ② COPT 解过验收核对：{ok_c}", flush=True)
print("[C] 判定：② 有解 → COPT 缺起点（A 方案成立）；② 无解或秒退 → 有起点也跑不动（走 B）", flush=True)
