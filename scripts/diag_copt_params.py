# 诊断：copt_adapter.solve_submatrix 新加三参数（MemLimit/RoundingHeurLevel/FAPHeurLevel）
# 哪个导致 24h trunc 窗口 UNKNOWN 无解。同一子矩阵分别按参数子集求解对比。
# 用法：python scripts/diag_copt_params.py   （约 2 分钟）
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.run_full import build_full_model
from src.simulation.trunc_strategy import TruncWindowStrategy, build_column_hours

model, raw = build_full_model(24, log_file=None, console_log=False, solver="copt")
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
mt_cols = np.array(sorted(col_of[v.name] for v in model.get_var("v_mt_coal").values())) \
    if "v_mt_coal" in model._vars else np.array([], dtype=int)

# 阶段 1/2（24h 秒级）
model.relax_integers()
assert model.solve() == "OPTIMAL"
x = model.get_solution()
if mt_cols.size:
    model.set_vtype_bulk([column_vars[c] for c in mt_cols], ["B"] * mt_cols.size)
    model.solve({"WorkLimit": 360.0, "MIPGap": 0.015, "MIPFocus": 1, "Heuristics": 0.2,
                 "DualReductions": 0})
    xm = model.get_solution()
    assert strat._feasible(A, rhs, sense, lb, ub, xm)
    x = xm
    fixed_m = np.round(x[mt_cols])
    lb[mt_cols], ub[mt_cols] = fixed_m, fixed_m

# 窗口 0-23h attempt-1 子模型（free=全部列）
sub = strat._submodel(A, rhs, sense, obj, lb, ub, vt, x, np.ones(n, dtype=bool))
print(f"[probe] 子模型 {sub['A'].shape[0]} 行×{sub['A'].shape[1]} 列", flush=True)

import coptpy as cp
from coptpy import COPT

VARIANTS = {
    "无新参": {},
    "MemLimit10": {COPT.Param.MemLimit: 10.0},
    "Rounding3": {COPT.Param.RoundingHeurLevel: 3},
    "FAP4": {COPT.Param.FAPHeurLevel: 4},
    "全三参": {COPT.Param.MemLimit: 10.0, COPT.Param.RoundingHeurLevel: 3,
              COPT.Param.FAPHeurLevel: 4},
}
for tag, params in VARIANTS.items():
    m = model.solver.env.createModel(f"probe_{tag}")
    m.setParam(COPT.Param.Logging, 0)
    m.setParam(COPT.Param.TimeLimit, 60.0)
    m.setParam(COPT.Param.RelGap, 0.015)
    for p, v in params.items():
        m.setParam(p, v)
    r = sub["rhs"].astype(float)
    row_lb = np.where(sense == ">", r, -COPT.INFINITY)
    row_ub = np.where(sense == "<", r, COPT.INFINITY)
    eq = sub["sense"] == "="
    row_lb[eq], row_ub[eq] = r[eq], r[eq]
    m.loadMatrix(sub["obj"], sub["A"].tocsc(), row_lb, row_ub,
                 sub["lb"], sub["ub"], vtype=sub["vt"])
    if sub["start"] is not None:
        start = np.asarray(sub["start"], dtype=float).copy()
        ic = np.isin(sub["vt"], ["B", "I"])
        start[ic] = np.round(start[ic])
        m.setMipStart(m.getVars(), list(start))
    t0 = time.time()
    try:
        m.solve()
        try:
            xs = np.array([v.x for v in m.getVars()])
            info = f"obj={m.objval:.2f}"
        except Exception:
            xs, info = None, "无解"
        print(f"[probe] {tag:12s} status={m.status} {info} {time.time()-t0:.1f}s", flush=True)
    except cp.CoptError as exc:
        print(f"[probe] {tag:12s} CoptError:{exc}", flush=True)
