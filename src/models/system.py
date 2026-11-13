#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:34
@Author  : niyilong, zhaotianhe and weiyutao(系统备用容量需求：包含总备用、热备用（煤电和气电）和冷备用（煤电和气电）)
@File    : system.py

系统级约束构建模块：跨分区的碳排放总量、新能源利用率、周级热/冷备用约束。

大类：
- 约束族：碳排放总量上限（煤电+气电）、新能源利用率下限（风/光实际/理论，
  省级）、周级热备用与冷备用下限（在线机组 / 煤电气电，按周最大负荷）
- 取数侧：各分区机组列表与备用需求均从 all_zones_data 遍历取

对应文档：
- Word《全部模型汇总-1106(5)》2.7 系统级约束条件：新能源利用率约束（省级）
  2.7.2、碳排放总量约束 2.7.3、备用约束 2.7.4（功率平衡 2.7.1 在 network.py）
- MATLAB doc/matlab/synergy_hainan_30_quick.m：1.15 省级参数及经济参数
  L574–611、1.22 按省汇总每周负荷峰值 L828–841、3.16 新能源利用率 L1464–1473、
  3.17 CO2 排放总量 L1474–1481、3.18 周负荷峰值与备用 L1482–1502
"""

from calendar import isleap
from collections import defaultdict

from ..core.model import Model
from ..core.expr import Expr
from ..data.reserve import group_reserve_zones, reserve_demands


def build_system_constraints(model: Model, sys_data: dict, all_zones_data: dict):
    """构建跨分区的系统级约束：碳排放总量、新能源利用率、周级热/冷备用。

    Args:
        model (Model): 代数建模容器。
        sys_data (dict): 系统级元数据（CO2 上限、利用率目标、求解时段数）。
        all_zones_data (dict): 全量数据字典（遍历各分区取机组与备用需求）。

    Returns:
        Expr: 备用不足惩罚成本（万元，MATLAB C_reserve_shortage=c·Δt·ΣR_shortage），
            无备用需求的分区时为 0.0。
    """
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    sys_st = sys_data["system"]["static"]
    
    # ─────────────────────────────────────────────────────────────────────────────
    # 1. 碳排放总量约束（保留但是注释）
    # ─────────────────────────────────────────────────────────────────────────────
    # 仅考虑煤电与气电的 CO2 排放
    total_co2_expr = 0.0
    co2_cap = sys_st.get("co2_emission_cap_t", None)
    
    # 2026-11-13 注释：碳帽停用期间以下累加从未进模型（31 台 × 8760 ≈ 27 万次链式加法白做）；
    # 恢复碳帽时与下方约束行一并取消注释（配套恢复 coal.py 的 model._coal_rate 挂载）
    # for zone in all_zones_data.get("zones", []):
    #     # 煤电排放：折线煤耗×每吨标煤CO₂因子（MATLAB CO2_th 同口径，煤耗折线由 coal.py 挂 model._coal_rate）
    #     # 煤电模块未建（单模块测试等场景）时无折线煤耗，跳过该段
    #     coal_rate = getattr(model, "_coal_rate", None)
    #     if coal_rate is not None:
    #         for unit in zone.get("coal", {}).get("units", []):
    #             factor = unit["static"]["co2_factor_t_per_t_coal"]
    #             for t in range(T):
    #                 total_co2_expr = total_co2_expr + coal_rate[unit["uid"], t] * dt * factor
    #
    #     # 气电排放（气电模块未建时无 P_gas 变量组，跳过该段）
    #     P_gas = model.get_var("P_gas") if "P_gas" in model._vars else None
    #     if P_gas is not None:
    #         for unit in zone.get("gas", {}).get("units", []):
    #             factor = unit["static"].get("co2_factor_t_per_wan_kwh", 0.0)
    #             for t in range(T):
    #                 total_co2_expr = total_co2_expr + P_gas[unit["uid"], t] * dt * factor

    # 碳帽暂不激活（2026-11-10 用户定）：上方排放表达式保留备查，恢复时取消下行注释
    # if co2_cap is not None:
    #     model.add_constr(total_co2_expr <= co2_cap, name="system_co2_cap") # Math: 碳排放总量约束 \quad \sum_i\sum_t E_{i,t} \le \bar{E}（煤电折线+气电线性）

    # ─────────────────────────────────────────────────────────────────────────────
    # 2. 新能源利用率约束（省级；对方 2026-11 版：友好电站弃电计入统计、
    #    短周期改用 re_utilization_period_target，等价替代原 T==8760 守卫）
    # ─────────────────────────────────────────────────────────────────────────────
    _build_re_utilization(model, sys_data["system"], all_zones_data.get("zones", []))

    # ─────────────────────────────────────────────────────────────────────────────
    # 3. 旋转备用容量约束（省级；对方 2026-11 版 + D1-B 改造：周峰值自算、
    #    氢/压空入热备用源、短缺变量软化计费；enforce_system_reserve=true 时为硬约束）
    # ─────────────────────────────────────────────────────────────────────────────
    return _build_reserve(model, sys_data["system"], all_zones_data.get("zones", []))


# 对应 MATLAB §3.18，汇总同一省份各分区的设备热备用。
HOT_RESERVE_SOURCES = (
    ("coal", "R_hot_coal"),
    ("gas", "R_hot_gas"),
    ("hydro", "R_hydro"),
    ("pumped_hydro", "R_ps_hot"),
    ("battery", "R_bat_hot"),
    ("hydrogen", "R_h2_hot"),
    ("caes", "R_caes_hot"),
)
# MATLAB R_cold_province 只汇总煤电和气电冷备用。
COLD_RESERVE_SOURCES = (("coal", "R_cold_coal"), ("gas", "R_cold_gas"))


def reserve_units(zones: list[dict], sources: tuple[tuple[str, str], ...]):
    """列出指定省份参与备用汇总的变量组和机组标识。

    Args:
        zones (list[dict]): 同省分区列表。
        sources (tuple): (资源段名, 变量组名) 对。

    Yields:
        tuple: (变量组名, 机组 uid)。
    """
    for zone in zones:
        for resource, name in sources:
            for unit in zone.get(resource, {}).get("units", []):
                # 径流式水电的 R_hydro 已由设备模型固定为零，与 MATLAB 仅计库容式等价。
                yield name, unit["uid"]


def _build_re_utilization(model: Model, system: dict, zones: list[dict]) -> None:
    """按 MATLAB §3.16 构建省级新能源利用率约束（弃电上限式，友好电站计入）。

    Args:
        model (Model): 代数建模容器。
        system (dict): system 段。
        zones (list[dict]): 分区列表。
    """
    static = system["static"]
    enabled = static.get("enable_re_utilization")
    if enabled is False:
        return

    T = system["periods"]
    dt = system["timestep_h"]
    target = static.get("re_utilization_target")
    if enabled:
        year_hours = (366 if isleap(system["year"]) else 365) * 24
        if T * dt != year_hours:
            target = static.get("re_utilization_period_target")
    if target is None or target <= 0:
        return

    zones_by_area = defaultdict(list)
    for zone in zones:
        zone_id = zone["zone_id"]
        # 显式开启时按省汇总。旧输入仍按分区统计普通风光。
        area_id = zone.get("province_id", zone_id) if enabled else zone_id
        zones_by_area[area_id].append(zone)

    for area_id, area_zones in zones_by_area.items():
        available = 0.0
        curtailed = 0.0
        for zone in area_zones:
            for resource in ("wind", "pv"):
                farms = zone.get(resource, {}).get("farms", [])
                if farms:
                    P_curt = model.get_var(f"P_{resource}_curt")
                    for farm in farms:
                        available += sum(farm["timeseries"]["available_t"])
                        curtailed += sum(P_curt[farm["uid"], t] for t in range(T))

                if enabled:
                    stations = zone.get("re_integrated", {}).get("stations", [])
                    for station in stations:
                        # 友好电站采用站内风光可用功率和弃电，站内充电属于消纳。
                        P_fr_curt = model.get_var(f"P_fr_{resource}_curt")
                        available += sum(station[resource]["available_t"])
                        curtailed += sum(P_fr_curt[station["uid"], t] for t in range(T))

        if available > 0:
            # Σ_{i,t} P_curt[i,t]·Δt ≤ (1 − 目标利用率)·Σ_{i,t} P_avail[i,t]·Δt。
            # 交叉相乘的电量约束避免以可用电量作除数。
            model.add_constr(curtailed * dt <= (1 - target) * available * dt,
                             name=f"re_utilization_{area_id}")


def _build_reserve(model: Model, system: dict, zones: list[dict]) -> Expr:
    """按 MATLAB §3.18 构建省级逐时冷热备用，返回备用缺额惩罚成本。

    Args:
        model (Model): 代数建模容器。
        system (dict): system 段。
        zones (list[dict]): 分区列表。

    Returns:
        Expr: 备用缺额惩罚成本（万元），无备用需求时为 0。
    """
    cost = Expr(0.0)
    if not any("reserve_requirement" in zone for zone in zones):
        return cost

    static = system["static"]
    enforce = static["enforce_system_reserve"]
    dt = system["timestep_h"]
    hot_price = static["hot_reserve_shortage_wan_yuan_per_wan_kwh"]
    cold_price = static["cold_reserve_shortage_wan_yuan_per_wan_kwh"]
    for province_id, area_zones in group_reserve_zones(zones).items():
        intervals = [(province_id, t) for t in range(system["periods"])]
        # MATLAB R_hot_shortage、R_cold_shortage 为非负连续变量。硬约束模式固定缺额为 0。
        shortage_ub = 0.0 if enforce else float("inf")
        hot_shortage = model.add_var("R_hot_shortage", index_set=intervals, ub=shortage_ub)
        cold_shortage = model.add_var("R_cold_shortage", index_set=intervals, ub=shortage_ub)
        hot_units = [(model.get_var(name), uid) for name, uid in reserve_units(area_zones, HOT_RESERVE_SOURCES)]
        cold_units = [(model.get_var(name), uid) for name, uid in reserve_units(area_zones, COLD_RESERVE_SOURCES)]

        # 周峰值自算（D1-B）：reserve_demands 从组内各分区负荷曲线逐周取 max
        for t, hot_required, cold_required in reserve_demands(system, area_zones):
            key = province_id, t
            # 对应 R_hot_province、R_cold_province，按同一省份的全部分区汇总。
            hot = sum(group[uid, t] for group, uid in hot_units)
            cold = sum(group[uid, t] for group, uid in cold_units)

            # 0 ≤ R_shortage ≤ R_required，R_province + R_shortage ≥ R_required。
            model.add_constr(hot_shortage[key] <= hot_required, name=f"sys_res_hot_shortage_max_{province_id}_{t}")
            model.add_constr(cold_shortage[key] <= cold_required, name=f"sys_res_cold_shortage_max_{province_id}_{t}")
            model.add_constr(hot + hot_shortage[key] >= hot_required, name=f"sys_res_hot_{province_id}_{t}")
            model.add_constr(cold + cold_shortage[key] >= cold_required, name=f"sys_res_cold_{province_id}_{t}")

            # C_reserve_shortage = Σ_{省,t}(c_hot×R_hot_shortage + c_cold×R_cold_shortage)×Δt。
            cost += (hot_price * hot_shortage[key] + cold_price * cold_shortage[key]) * dt
    return cost

