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


EXPECTED_CONSTRS = {
    "coal": {
        "coal_logic": 288, "coal_mutex": 288, "coal_maint": 288,
        "coal_pmin": 288, "coal_pmax": 288,
        "coal_ramp_up": 288, "coal_ramp_down": 288,
        "coal_cold_off": 288, "coal_cold_maint": 288,
        "coal_min_up": 212, "coal_min_down": 212,
    },
}


EXPECTED_OBJECTIVE = {
    "coal": {
        "appear": ["P_coal", "u_coal", "y_st_coal", "y_sd_coal"],
        "forbid": ["R_hot_coal", "R_cold_coal"],
        "quad": ["P_coal"],
    },
}



def truncate(obj, T):
    if isinstance(obj, dict): return {k: truncate(v, T) for k, v in obj.items()}
    if isinstance(obj, list):
        return obj[:N] if len(obj) == T else [truncate(v, T) for v in obj]
    return obj


def report_var_groups(model: Model, name):
    """按变量组打印数量，与变量总数互核。

    Args:
        model (Model): build 完成后的模型容器。
        name (str): 模块名（打印用）。

    Returns:
        None: 明细直接打印到控制台。
    """
    print(f"{name} 变量组明细：")
    total = 0
    for var_name, v in model._vars.items():
        n = len(v) if isinstance(v, dict) else 1
        vt = (next(iter(v.values())) if isinstance(v, dict) else v).vtype
        print(f"  {var_name:<16} {vt}  {n}")
        total += n
    flag = "一致" if total == model.num_vars else "WARN: 与 NumVars 不一致，有变量未登记"
    print(f"  合计 {total} vs NumVars {model.num_vars}，{flag}")


def check_constr_families(model, name, lp_path):
    """数 LP 各约束族行数，对手算预期表比对。

    Args:
        model (Model): build 完成后的模型容器。
        name (str): 模块名。
        lp_path (str): LP 文件路径。

    Returns:
        None: 明细直接打印。
    """
    expected = EXPECTED_CONSTRS.get(name, {})
    if not expected:
        return
    counts = dict.fromkeys(expected, 0)
    total = 0
    in_st = False
    with open(lp_path, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s in ("Subject To", "Bounds", "Binaries", "Generals", "End"):
                in_st = (s == "Subject To")
                continue
            if in_st and ":" in s:
                row = s.split(":", 1)[0]
                total += 1
                for f in expected:
                    if row.startswith(f + "_"):
                        counts[f] += 1
    print(f"{name} 约束族明细：")
    for f, exp in expected.items():
        mark = "✓" if counts[f] == exp else "≠ 预期 " + str(exp)
        print(f"  {f:<18} {counts[f]:>5}  {mark}")
    unmatched = total - sum(counts.values())
    num = model.num_constrs
    print(f"  未匹配已知族的行 {unmatched}")
    print(f"  合计 {total} vs NumConstrs {num}，{'一致' if total == num else 'WARN'}")


def check_objective(name, lp_path):
    """核对 LP 目标段结构：变量族进出、零成本变量、二次项归属、每族系数取值个数。

    系数的具体数值仍须人工抽一台机组手算（对照文档 LP 验证记录）。

    Args:
        name (str): 模块名。
        lp_path (str): LP 文件路径。

    Returns:
        None: 明细直接打印。
    """
    spec = EXPECTED_OBJECTIVE.get(name, {})
    if not spec:
        return
    lin, quad = [], set()  # lin: (系数, 变量名)；quad: 二次项变量名
    in_obj = False
    with open(lp_path, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s == "Minimize":
                in_obj = True
                continue
            if s in ("Subject To", "Bounds", "Binaries", "End"):
                break
            if not in_obj or not s:
                continue
            if "^2" in s:  # 二次项行只取 ^2 前的变量名
                toks = s.split()
                quad.update(t for i, t in enumerate(toks[:-1]) if toks[i + 1] == "^2")
                continue
            toks = s.split()
            for i, t in enumerate(toks[:-1]):
                try:
                    c = float(t)
                except ValueError:
                    continue
                lin.append((c, toks[i + 1]))
    print(f"{name} 目标段结构：")
    for f in spec["appear"]:
        coefs = {c for c, v in lin if v.startswith(f + "_")}
        print(f"  {f:<14} 系数取值 {len(coefs)} 个（应=参数不同的台数）" if coefs
              else f"  {f:<14} WARN: 未出现在目标段")
    for f in spec["forbid"]:
        hit = any(v.startswith(f + "_") for _, v in lin)
        print(f"  {f:<14} {'WARN: 零成本变量出现在目标段' if hit else '未出现 ✓'}")
    bad = {v for v in quad if not any(v.startswith(f + "_") for f in spec["quad"])}
    print(f"  二次项变量 {len(quad)} 个，族外 {len(bad)} 个（应 0）")



def main(models: List[str]):
    # 读取数据
    raw = DataLoader(r"examples/psopt_data_1030_已填充_标注版(1).json", is_local_dev=True).load()
    T = raw["system"]["periods"]
    raw = truncate(raw, T)
    raw["system"]["periods"] = N
    DataValidator(raw, models=models).validate()

    for name in models:
        model: Model = Model(solver=GurobiAdapter())
        expr = BUILDS[name](model, raw["zones"][0], raw)
        model.set_objective(expr)
        m = model.solver.model # solver子类自定义的model
        
        report_var_groups(model, name)
        
        model.write_lp(f"output/check_{name}.lp")
        print(f"{name}: 变量 {model.num_vars}, 约束 {model.num_constrs} -> output/check_{name}.lp")
        check_constr_families(model, name, f"output/check_{name}.lp")
        check_objective(name, f"output/check_{name}.lp")
        
if __name__ == "__main__":
    # 要核对的模块名，改这里，可多个：["coal", "gas"]
    models = ["coal"]
    main(models)