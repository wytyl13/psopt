#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/03 16:49
@Author  : weiyutao
@File    : check_one.py
"""
import os
import sys
from pathlib import Path
from typing import List
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.data.loader import DataLoader
from src.data.validator import DataValidator
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter
from src.models import (
    build_coal, 
    build_gas, 
    build_biomass, 
    build_nuclear,
    build_hydro, 
    build_renewable, 
    build_csp, 
    build_re_integrated,
    build_storage, 
    build_load_and_dr
)

os.makedirs("output", exist_ok=True)

BUILDS = {
    "coal": build_coal, 
    "gas": build_gas, 
    "biomass": build_biomass,
    "nuclear": build_nuclear, 
    "hydro": build_hydro, 
    "renewable": build_renewable,
    "csp": build_csp, 
    "re_integrated": build_re_integrated,
    "storage": build_storage, 
    "load": build_load_and_dr
}

N = 24


def truncate(obj, T):
    if isinstance(obj, dict): return {k: truncate(v, T) for k, v in obj.items()}
    if isinstance(obj, list):
        return obj[:N] if len(obj) == T else [truncate(v, T) for v in obj]
    return obj


def main(models: List[str]):
    # 读取数据
    raw = DataLoader(r"examples/psopt_data_1030_已填充_标注版(1).json", is_local_dev=True).load()
    T = raw["system"]["periods"]
    raw = truncate(raw, T)
    raw["system"]["periods"] = N
    DataValidator(raw, models=models).validate()

    for name in models:
        model = Model(solver=GurobiAdapter())
        BUILDS[name](model, raw["zones"][0], raw)
        m = model.solver.model
        m.write(f"output/check_{name}.lp")
        print(f"{name}: 变量 {m.NumVars}, 约束 {m.NumConstrs} -> output/check_{name}.lp")


if __name__ == "__main__":
    # 要核对的模块名，改这里，可多个：["coal", "gas"]
    models = ["coal"]
    main(models)