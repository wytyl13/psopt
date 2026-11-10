#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/03 16:49
@Author  : weiyutao
@File    : check_one.py

单模块 LP 核对脚本：逐模块构建、导出 LP 并核对变量组/约束族/目标段结构。

用法：改 __main__ 处 models 列表（BUILDS 的键，可多个），然后运行
  python scripts/check_one.py
每模块输出三项：变量组明细（与 NumVars 互核）、LP 约束族行数
（对手算预期表 EXPECTED_CONSTRS）、目标段结构（EXPECTED_OBJECTIVE：
变量族进出、零成本变量、二次项归属）。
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


# ─────────────────────────────────────────────────────────────────────────────
# 模块常量表（构建函数 / 约束族预期 / 目标段预期）
# ─────────────────────────────────────────────────────────────────────────────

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
        # 检修优化：288=12台×24h（maintenance_day 全>0），mt_once=12 每台1条，
        # heat_run/nomaint=24=1台供暖机组（海口新厂#1）×1月窗24个供暖小时（日历已按MATLAB同步）
        "coal_m_def": 288, "coal_mt_allow": 288, "coal_mt_once": 0,
        "coal_heat_run": 24, "coal_heat_nomaint": 24,
        "coal_pmin": 288, "coal_pmax": 288,
        # A′ 分段线性化：P 定义等式 288=12台×24h（δ 各段用量与 P 锁死，见 doc/煤耗二次曲线与分段线性化.md）
        "coal_pwl_def": 288,
        "coal_ramp_up": 288, "coal_ramp_down": 288,
        "coal_cold_off": 288, "coal_cold_maint": 288,
        "coal_min_up": 212, "coal_min_down": 212,
        # 初态决策变量边界 2 条/台（u_init/P_init 建于变量区，边界按 t=0 供暖态取值）
        "coal_init_pmin": 12, "coal_init_pmax": 12,
    },
    # 24h、1 分区、4 家全 cut：削减上限 4×24、年限额 4（日限额段已注释 2026-11-10）、负荷等式+失负荷边界各 24
    "load": {
        "dr_cut_max": 96, "dr_daily_max": 0, "dr_annual_max": 4,
        "load_balance": 24, "shed_bound": 24,
    },
    # 24h、19 台：456=19×24；heat_run 24=洋浦（heating_unit=1）全年必开；
    # 前向窗截断 min_up 361=19台×19（min_up_h=6，t≤18）、min_down 399=19台×21（min_down_h=4，t≤20）；
    # 初态边界 2 条/台
    "gas": {
        "gas_logic": 456, "gas_mutex": 456, "gas_maint": 456,
        "gas_heat_run": 24,
        "gas_pmin": 456, "gas_pmax": 456,
        "gas_ramp_up": 456, "gas_ramp_down": 456,
        "gas_cold_off": 456, "gas_cold_maint": 456,
        "gas_init_pmin": 19, "gas_init_pmax": 19,
        "gas_min_up": 361, "gas_min_down": 399,
    },
}


EXPECTED_OBJECTIVE = {
    "coal": {
        # A′：P_coal 不再进目标（成本由 delta_coal_* 分段承载），目标无二次项（MIQP→MILP）
        "appear": ["u_coal", "y_st_coal", "y_sd_coal", "delta_coal"],
        "forbid": ["P_coal", "R_hot_coal", "R_cold_coal", "m_coal", "v_mt_coal"],
        "quad": [],
    },
    # actual_load 被等式钉住，不进成本；P_shed/P_dr_cut 各一族线性成本
    "load": {
        "appear": ["P_shed", "P_dr_cut"],
        "forbid": ["actual_load"],
        "quad": [],
    },
    # 气电燃料线性：P_gas 直接进目标（气耗 q×气价+碳价，区别于煤电折线 δ 承载成本）；
    # u/R_hot/R_cold 零成本
    "gas": {
        "appear": ["P_gas", "y_st_gas", "y_sd_gas"],
        "forbid": ["u_gas", "R_hot_gas", "R_cold_gas"],
        "quad": [],
    },
}



# ─────────────────────────────────────────────────────────────────────────────
# 时序截取工具
# ─────────────────────────────────────────────────────────────────────────────

def truncate(obj, T):
    """长度等于全年的时序截到 N，其余结构递归。

    Args:
        obj: 任意结构的数据（dict / list / 标量）。
        T (int): 全年长度（8760），仅该长度的 list 被截断。

    Returns:
        截断后的同结构数据。
    """
    if isinstance(obj, dict): return {k: truncate(v, T) for k, v in obj.items()}
    if isinstance(obj, list):
        return obj[:N] if len(obj) == T else [truncate(v, T) for v in obj]
    return obj


# ─────────────────────────────────────────────────────────────────────────────
# 核对函数（变量组 / 约束族 / 目标段）
# ─────────────────────────────────────────────────────────────────────────────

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



# ─────────────────────────────────────────────────────────────────────────────
# 命令行入口
# ─────────────────────────────────────────────────────────────────────────────

def main(models: List[str]):
    """逐模块构建模型、导出 LP 并执行三项核对。

    Args:
        models (List[str]): 要核对的模块名列表（BUILDS 的键）。

    Returns:
        None: 明细直接打印到控制台。
    """
    # 读取数据
    raw = DataLoader(r"examples/psopt_data_1030_已填充_标注版(1).json", is_local_dev=True).load()
    T = raw["system"]["periods"]
    heating_annual = raw["system"]["timeseries"]["is_heating_t"] # 年度供暖日历，检修开工可行集按全年算，不随 N 截
    raw = truncate(raw, T)
    raw["system"]["timeseries"]["is_heating_t"] = heating_annual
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
    models = ["coal", "load", "gas"]
    main(models)