# scripts/debug_iis.py
"""构建全年模型，松弛整数后导出 LP 文件（write 不受 license 规模限制）。"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


def build_model():
    loader = DataLoader(os.path.join("examples", "hainan_2030.jsonc"), is_local_dev=True)
    raw_data = loader.load()
    DataValidator(raw_data).validate()

    model = Model(solver=GurobiAdapter())
    cost_expressions = []
    for zone in raw_data["zones"]:
        for fn in (build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
                   build_renewable, build_csp, build_re_integrated, build_storage,
                   build_load_and_dr):
            cost_expressions.append(fn(model, zone, raw_data))
        build_network(model, zone, raw_data, raw_data)
    build_system_constraints(model, raw_data, raw_data)
    build_objective(model, cost_expressions)
    return model


if __name__ == "__main__":
    model = build_model()
    model.relax_integers()
    gm = model.solver.model
    gm.update()
    print("NumVars", gm.NumVars, "NumConstrs", gm.NumConstrs)
    os.makedirs("output", exist_ok=True)
    gm.write("output/debug_relaxed.lp")
    print("written: output/debug_relaxed.lp")
