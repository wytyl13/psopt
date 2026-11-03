# export_small_lp.py
"""
截取前 N 小时数据，重建模型并导出小 LP 供人工核对。
用法: python export_small_lp.py [N]   (默认 24)
"""

import sys

from src.data.loader import DataLoader
from src.data.validator import DataValidator
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter

from src.models import (
    build_objective,
    build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
    build_renewable, build_csp, build_re_integrated,
    build_storage,
    build_load_and_dr, build_network, build_system_constraints,
)

N = int(sys.argv[1]) if len(sys.argv) > 1 else 24


def truncate(obj, periods):
    """递归截断所有长度等于 periods 的时序数组到前 N 小时。"""
    if isinstance(obj, dict):
        return {k: truncate(v, periods) for k, v in obj.items()}
    if isinstance(obj, list):
        if len(obj) == periods:
            return obj[:N]
        return [truncate(v, periods) for v in obj]
    return obj


def main():
    raw_data = DataLoader("examples/hainan_2030.jsonc", is_local_dev=True).load()
    periods = raw_data["system"]["periods"]
    raw_data = truncate(raw_data, periods)
    raw_data["system"]["periods"] = N

    DataValidator(raw_data).validate()

    model = Model(solver=GurobiAdapter())
    cost_expressions = []
    for zone in raw_data["zones"]:
        for build in (build_coal, build_gas, build_biomass, build_nuclear,
                      build_hydro, build_renewable, build_csp, build_re_integrated,
                      build_storage, build_load_and_dr):
            cost_expressions.append(build(model, zone, raw_data))
        build_network(model, zone, raw_data, raw_data)
    build_system_constraints(model, raw_data, raw_data)
    build_objective(model, cost_expressions)

    m = model.solver.model
    out = f"output/model_{N}h.lp"
    m.write(out)
    print(f"变量 {m.NumVars}, 约束 {m.NumConstrs} -> {out}")


if __name__ == "__main__":
    main()
