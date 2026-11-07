#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/06
@Author  : weiyutao
@File    : test_strategy_coal.py

煤电单独过 5 阶段求解策略，验证待办①修法（解后窗前固定已采信时段 + 阶段4排除 v_mt）：
  断言1：每台机组恰好一个检修开工时点（年度 Σv==1 落地）
  断言2：检修段 [s, s+L) 内 u=0（检修不开机）
  断言3：供暖机组检修块整段避开供暖期（mask 生效）
  5 阶段全程能跑通本身即验证：历史固定后阶段 3 不出现窗间矛盾不可行。

用法：python scripts/test_strategy_coal.py [horizon] [window_size] [step_size]
  默认 8760 336 168；首次建议先短跑：python scripts/test_strategy_coal.py 2016
"""
import logging
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.data.loader import DataLoader
from src.data.validator import DataValidator
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter
from src.solver.copt_adapter import CoptAdapter
from src.models import build_coal
from src.simulation.strategy import FiveStageStrategy


def truncate(obj, full: int, n: int):
    """长度等于全年的时序截到 n，其余结构递归（同 check_one 做法）。"""
    if isinstance(obj, dict):
        return {k: truncate(v, full, n) for k, v in obj.items()}
    if isinstance(obj, list):
        return obj[:n] if len(obj) == full else [truncate(v, full, n) for v in obj]
    return obj


def main(horizon: int, window_size: int, step_size: int) -> bool:
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    raw = DataLoader(r"examples/psopt_data_1030_已填充_标注版(1).json", is_local_dev=True).load()
    is_heating = raw["system"]["timeseries"]["is_heating_t"] # 年度供暖日历，不随 horizon 截
    year = raw["system"]["year"]
    full = raw["system"]["periods"]
    if horizon < full:
        raw = truncate(raw, full, horizon)
        raw["system"]["timeseries"]["is_heating_t"] = is_heating
    raw["system"]["periods"] = horizon
    DataValidator(raw, models=["coal"]).validate()

    model = Model(solver=GurobiAdapter(mip_gap=0.05))
    # model = Model(solver=CoptAdapter(mip_gap=0.05))
    expr = build_coal(model, raw["zones"][0], raw)
    model.set_objective(expr)

    n_bin = sum(len(model.get_var(n)) for n in model.get_binary_var_names())
    print(f"模型规模：变量 {model.num_vars}（二进制 {n_bin}，连续 {model.num_vars - n_bin}），约束 {model.num_constrs}")

    strategy = FiveStageStrategy(model, total_periods=horizon,
                                 window_size=window_size, step_size=step_size)
    strategy.run()

    # ── 检修决策核对 ─────────────────────────────────────────────
    print("\n==== 检修决策核对 ====")
    v = model.get_var("v_mt_coal")
    u = model.get_var("u_coal")
    ok = True
    for unit in raw["zones"][0]["coal"]["units"]:
        uid = unit["uid"]
        st = unit["static"]
        L = math.ceil(24 * st["maintenance_day"])
        starts = [t for t in range(horizon) if model.get_value(v[uid, t]) > 0.5]
        if L == 0:
            print(f"{uid:<14} 无检修义务，开工数 {len(starts)}（应 0）{'✓' if not starts else '✗'}")
            ok = ok and not starts
            continue
        if len(starts) != 1:
            ok = False
            print(f"{uid:<14} L={L:<4} ✗ 开工数 {len(starts)} ≠ 1：{starts}")
            continue
        s = starts[0]
        block = range(s, min(s + L, horizon))
        u_zero = all(model.get_value(u[uid, t]) < 0.5 for t in block)
        heat_free = all(is_heating[t] == 0 for t in block)
        marks = []
        if not u_zero:
            ok = False
            marks.append("✗ 检修段有开机")
        if st["heating_unit"] and not heat_free:
            ok = False
            marks.append("✗ 检修撞供暖期")
        day = datetime(year, 1, 1) + timedelta(hours=s)
        print(f"{uid:<14} L={L:<4} 开工=第{s}小时（{day:%m-%d %H}时）"
              f"{'✓' if not marks else ' '.join(marks)}")
    print("==== 全部通过 ✓ ====" if ok else "==== 存在失败 ✗ ====")
    return ok


if __name__ == "__main__":
    h = int(sys.argv[1]) if len(sys.argv) > 1 else 8760
    w = int(sys.argv[2]) if len(sys.argv) > 2 else 336
    st = int(sys.argv[3]) if len(sys.argv) > 3 else 168
    sys.exit(0 if main(h, w, st) else 1)
