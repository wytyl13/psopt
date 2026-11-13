#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/03 16:49
@Author  : weiyutao
@File    : check_one.py

单模块 LP 核对脚本：逐模块构建、导出 LP 并核对变量组/约束族/目标段结构。

用法：命令行传模块名（BUILDS 的键，可多个），或改 __main__ 处默认列表，然后运行
  python scripts/check_one.py biomass csp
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
    "battery": build_storage,
    "storage": build_storage,
    "load": build_load_and_dr
}

N = 24


EXPECTED_CONSTRS = {
    "coal": {
        "coal_logic": 288, "coal_mutex": 288, "coal_maint": 288,
        # 检修优化：288=12台×24h（maintenance_day 全>0），mt_once=12 每台1条，
        # heat_run/nomaint=24=1台供暖机组（海口新厂#1）×1月窗24个供暖小时（日历已按MATLAB同步）
        # 检修累计式（2026-11-11）：coal_mt_cnt0=12 每台1条初值，coal_mt_cnt=288 递推，
        # coal_m_def 改差分式（每行 ≤3 非零元，替代稠密滑窗和，见 DECISIONS 同日条）
        "coal_mt_cnt0": 12, "coal_mt_cnt": 288,
        "coal_m_def": 288, "coal_mt_allow": 288, "coal_mt_once": 0,
        "coal_heat_run": 24, "coal_heat_nomaint": 24,
        "coal_pmin": 288, "coal_pmax": 288,
        # A′ 分段线性化：P 定义等式 288=12台×24h（δ 各段用量与 P 锁死，见 doc/煤耗二次曲线与分段线性化.md）
        "coal_pwl_def": 288,
        "coal_ramp_up": 288, "coal_ramp_down": 288,
        "coal_cold_off": 288, "coal_cold_maint": 288,
        # 最小启停尾端截断（2026-11-11 同步方案 #5）：每 t 一行（整窗或截断到周期末），288=12台×24h
        "coal_min_up": 288, "coal_min_down": 288,
        # 初态决策变量边界 2 条/台（u_init/P_init 建于变量区，边界按 t=0 供暖态取值）
        "coal_init_pmin": 12, "coal_init_pmax": 12,
    },
    # 24h、1 分区、4 家全 cut：削减上限/响应状态邀约各 4×24、年限额 4（日限额段已注释 2026-11-10）、负荷等式+失负荷边界各 24；
    # 滑窗 84=Σ(T−L_i)：A=24−4、B/C/D=24−3、24−2、24−3（L=floor(max_response_duration_h)，2026-11-11 同步方案 #1）
    "load": {
        "dr_cut_max": 96, "dr_cut_z_avail": 96, "dr_cut_dur": 84,
        "dr_daily_max": 0, "dr_annual_max": 4,
        "load_balance": 24, "shed_bound": 24,
    },
    # 24h、19 台：456=19×24；heat_run 24=洋浦（heating_unit=1）全年必开；
    # 最小启停尾端截断（2026-11-11 同步方案 #5）：min_up/min_down 每 t 一行（整窗或截断到周期末），
    # 各 456=19台×24h（原前向窗跳过式 361/399 已废）；
    # 初态边界 2 条/台
    "gas": {
        "gas_logic": 456, "gas_mutex": 456, "gas_maint": 456,
        "gas_heat_run": 24,
        "gas_pmin": 456, "gas_pmax": 456,
        "gas_ramp_up": 456, "gas_ramp_down": 456,
        "gas_cold_off": 456, "gas_cold_maint": 456,
        "gas_init_pmin": 19, "gas_init_pmax": 19,
        "gas_min_up": 456, "gas_min_down": 456,
    },
    # 24h、7 台（对方 2026-11 合入版：启停优化决策 u_bio/y_st/y_sd + V/W 递推计数；
    # start/stop_count 前缀含 initial 行：175=168 逐时 + 7 初值）
    "biomass": {
        "bio_logic": 168, "bio_mutex": 168, "bio_maint": 168,
        "bio_pmin": 168, "bio_pmax": 168,
        "bio_min_up": 168, "bio_min_down": 168,
        "bio_annual_energy": 7,
        "bio_start_count": 175, "bio_start_online": 168, "bio_start_prev_offline": 168,
        "bio_stop_count": 175, "bio_stop_offline": 168, "bio_stop_prev_online": 168,
    },
    # 24h、5 台：120=5×24；初态边界 2 条/台（P_nuc_init 新增）
    "nuclear": {
        "nuc_state": 120, "nuc_pmin": 120, "nuc_pmax": 120,
        "nuc_ramp_up": 120, "nuc_ramp_down": 120,
        "nuc_init_pmin": 5, "nuc_init_pmax": 5,
    },
    # 24h、4 台全库容式：96=4×24；balance 为调节期电量平衡每台 1 条（年度）
    "hydro": {
        "hydro_res_balance": 4,
        "hydro_res_pmin": 96, "hydro_res_pmax": 96, "hydro_res_rmax": 96,
    },
    # 24h、风 2 场 + 光 1 场：P_act+P_curt=available 平衡式
    "renewable": {
        "wind_balance": 48, "pv_balance": 24,
    },
    # 24h、1 台：14 族×24 + 循环 1 + 初态 4（E/P/u_csp_initial 新增）
    "csp": {
        "csp_unit_commitment": 24, "csp_start_stop_mutex": 24,
        "csp_power_min": 24, "csp_power_max": 24, "csp_power_conversion": 24,
        "csp_ramp_up": 24, "csp_ramp_down": 24,
        "csp_heat_balance": 24, "csp_storage_balance": 24,
        "csp_storage_min": 24, "csp_storage_max": 24,
        "csp_charge_max": 24, "csp_charge_solar_limit": 24, "csp_discharge_max": 24,
        "csp_storage_cycle": 1,
        "csp_initial_power_min": 1, "csp_initial_power_max": 1,
        "csp_initial_storage_min": 1, "csp_initial_storage_max": 1,
    },
    # 24h、1 站：11 族×24 + 末时 SOC 1 + 初态 2（E_fr_es_initial 新增）
    "re_integrated": {
        "fr_w_bal": 24, "fr_pv_bal": 24, "fr_out_bal": 24,
        "fr_charge_src": 24, "fr_ch_dis_mutex": 24,
        "fr_ch_max": 24, "fr_dis_max": 24, "fr_grid_ch_max": 24,
        "fr_soc_bal": 24, "fr_soc_min": 24, "fr_soc_max": 24,
        "fr_soc_initial_min": 1, "fr_soc_initial_max": 1, "fr_soc_final": 1,
    },
    # 电池单独入口（zone 过滤只建电化学储能）：soc_min/max 25=24 逐时 + 1 初值行
    "battery": {
        "bat_ch_max": 24, "bat_dis_max": 24,
        "bat_soc_min": 25, "bat_soc_max": 25, "bat_soc_bal": 24, "bat_soc_final": 1,
        "bat_hot_power": 24, "bat_hot_energy": 24,
    },
    # 储能全家桶 1674 = 电池 171 + 压空 195 + 氢 267 + 抽蓄 897 + 方向一致 144；
    # 抽蓄 2026-11-12 拆 3 台（琼中1/2/3）：单机族 ×3 台；
    # 2026-11-13 分区储能方向一致（storage_direction_consistency=true，开关建在
    # 六台储能同分区上）：原抽蓄 zone 方向族 168 行撤，换 sto_zone_mutex 24 +
    # 四类 *_zone_* 族 288（电池/氢/压空 24×2 各，抽蓄 72×2）；
    # h2_bal 前缀含 bal_final 行（25=24 逐时 + 1 末时）；四设备均含初值边界与热备用电量校验
    "storage": {
        "bat_ch_max": 24, "bat_dis_max": 24,
        "bat_soc_min": 25, "bat_soc_max": 25, "bat_soc_bal": 24, "bat_soc_final": 1,
        "bat_hot_power": 24, "bat_hot_energy": 24,
        "bat_zone_ch": 24, "bat_zone_dis": 24,
        "caes_mutex": 24, "caes_ch_max": 24, "caes_dis_min": 24,
        "caes_soc_bal": 24, "caes_soc_min": 24, "caes_soc_max": 24, "caes_soc_final": 1,
        "caes_initial_min": 1, "caes_initial_max": 1,
        "caes_hot_power": 24, "caes_hot_energy": 24,
        "caes_zone_ch": 24, "caes_zone_dis": 24,
        "h2_el_available": 24, "h2_el_min": 24, "h2_el_max": 24,
        "h2_fc_min": 24, "h2_fc_max": 24, "h2_mutex": 24,
        "h2_sot_min": 24, "h2_sot_max": 24, "h2_bal": 25,
        "h2_initial_min": 1, "h2_initial_max": 1,
        "h2_hot_power": 24, "h2_hot_inventory": 24,
        "h2_zone_ch": 24, "h2_zone_dis": 24,
        "ps_mutex": 72, "ps_gen_maint": 72, "ps_pump_maint": 72,
        "ps_pump_min": 72, "ps_pump_max": 72,
        "ps_soc_bal": 72, "ps_soc_min": 72, "ps_soc_max": 72, "ps_soc_final": 3,
        "ps_initial_min": 3, "ps_initial_max": 3,
        "ps_hot_power": 72, "ps_hot_energy": 72,
        "ps_sto_zone_gen": 72, "ps_sto_zone_pump": 72,
        "sto_zone_mutex": 24,
    },
}


EXPECTED_OBJECTIVE = {
    "coal": {
        # A′：P_coal 不再进目标（成本由 delta_coal_* 分段承载），目标无二次项（MIQP→MILP）
        "appear": ["u_coal", "y_st_coal", "y_sd_coal", "delta_coal"],
        "forbid": ["P_coal", "R_hot_coal", "R_cold_coal", "m_coal", "v_mt_coal", "MT_count_coal"],
        "quad": [],
    },
    # actual_load 被等式钉住，不进成本；P_shed/P_dr_cut 各一族线性成本；z_dr_cut 纯状态变量不进成本
    "load": {
        "appear": ["P_shed", "P_dr_cut"],
        "forbid": ["actual_load", "z_dr_cut"],
        "quad": [],
    },
    # 气电燃料线性：P_gas 直接进目标（气耗 q×气价+碳价，区别于煤电折线 δ 承载成本）；
    # u/R_hot/R_cold 零成本
    "gas": {
        "appear": ["P_gas", "y_st_gas", "y_sd_gas"],
        "forbid": ["u_gas", "R_hot_gas", "R_cold_gas"],
        "quad": [],
    },
    # 生物质（对方合入版）：燃料+启停成本线性；V/W 计数递推变量零成本
    "biomass": {
        "appear": ["P_bio", "y_st_bio", "y_sd_bio"],
        "forbid": ["u_bio", "u_bio_init", "V_bio_count", "W_bio_count"],
        "quad": [],
    },
    # 核电：燃料成本线性，u 由检修计划钉住零成本
    "nuclear": {
        "appear": ["P_nuc"],
        "forbid": ["u_nuc", "P_nuc_init"],
        "quad": [],
    },
    # 水电：弃水惩罚按调节期电量计，P/R 逐时变量零成本
    "hydro": {
        "appear": ["E_hydro_curt"],
        "forbid": ["P_hydro", "R_hydro"],
        "quad": [],
    },
    # 风光：仅弃电惩罚进目标，实发/弃电互补平衡钉住
    "renewable": {
        "appear": ["P_wind_curt", "P_pv_curt"],
        "forbid": ["P_wind_act", "P_pv_act"],
        "quad": [],
    },
    # 光热：发电量计量成本；储热/汽轮机启停变量零成本
    "csp": {
        "appear": ["P_csp"],
        "forbid": ["E_csp_hs", "Q_csp_in", "Q_csp_out", "Q_csp_ps", "Q_csp_curt",
                   "u_csp_ch", "u_csp_sp", "y_st_csp", "y_sd_csp"],
        "quad": [],
    },
    # 一体化：弃电惩罚 + 电池充放电成本；出力/荷电状态零成本
    "re_integrated": {
        "appear": ["P_fr_wind_curt", "P_fr_pv_curt", "P_fr_es_c", "P_fr_es_d"],
        "forbid": ["P_fr_out", "P_fr_wind_out", "P_fr_grid_ch", "E_fr_es",
                   "u_fr_es_c", "u_fr_es_d"],
        "quad": [],
    },
    # 电池（单独入口）/储能全家桶：目标仅固定运维常数项，全部运行变量零成本
    "battery": {
        "appear": [],
        "forbid": ["P_bat_c", "P_bat_d", "E_bat", "u_bat_c", "R_bat_hot"],
        "quad": [],
    },
    "storage": {
        "appear": [],
        "forbid": ["P_bat_c", "P_bat_d", "E_bat", "u_bat_c", "R_bat_hot",
                   "P_ps_g", "P_ps_p", "E_ps", "u_ps_g", "u_ps_p", "R_ps_hot",
                   "P_h2_el", "P_h2_fc", "H2_tank", "u_h2_el", "u_h2_fc", "R_h2_hot",
                   "P_caes_c", "P_caes_d", "E_caes", "u_caes_c", "u_caes_d", "R_caes_hot"],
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
        zone = raw["zones"][0]
        if name == "battery":
            # 单独核对电化学储能，避免其他储能设备的变量和成本混入 LP。
            zone = {"battery": zone.get("battery", {})}
        expr = BUILDS[name](model, zone, raw)
        model.set_objective(expr)
        m = model.solver.model # solver子类自定义的model

        report_var_groups(model, name)

        model.write_lp(f"output/check_{name}.lp")
        print(f"{name}: 变量 {model.num_vars}, 约束 {model.num_constrs} -> output/check_{name}.lp")
        check_constr_families(model, name, f"output/check_{name}.lp")
        check_objective(name, f"output/check_{name}.lp")

if __name__ == "__main__":
    # 要核对的模块名：命令行传入（可多个，如 python scripts/check_one.py coal gas），
    # 不传时用下面的默认列表
    main(sys.argv[1:] or ["coal", "load", "gas"])