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

from ..core.model import Model
from ..core.expr import Expr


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
    
    for zone in all_zones_data.get("zones", []):
        # 煤电排放：折线煤耗×每吨标煤CO₂因子（MATLAB CO2_th 同口径，煤耗折线由 coal.py 挂 model._coal_rate）
        coal_rate = model._coal_rate
        for unit in zone.get("coal", {}).get("units", []):
            factor = unit["static"]["co2_factor_t_per_t_coal"]
            for t in range(T):
                total_co2_expr = total_co2_expr + coal_rate[unit["uid"], t] * dt * factor
                
        # 气电排放
        P_gas = model.get_var("P_gas")
        for unit in zone.get("gas", {}).get("units", []):
            factor = unit["static"].get("co2_factor_t_per_wan_kwh", 0.0)
            for t in range(T):
                total_co2_expr = total_co2_expr + P_gas[unit["uid"], t] * dt * factor

    # 碳帽暂不激活（2026-11-10 用户定）：上方排放表达式保留备查，恢复时取消下行注释
    # if co2_cap is not None:
    #     model.add_constr(total_co2_expr <= co2_cap, name="system_co2_cap") # Math: 碳排放总量约束 \quad \sum_i\sum_t E_{i,t} \le \bar{E}（煤电折线+气电线性）

    # ─────────────────────────────────────────────────────────────────────────────
    # 2. 新能源利用率约束 (省级)
    # ─────────────────────────────────────────────────────────────────────────────
    re_target = sys_st.get("re_utilization_target", None)
    if re_target is not None and re_target > 0 and T == 8760: # 仅完整自然年应用annual目标
        for zone in all_zones_data.get("zones", []):
            zone_id = zone["zone_id"]
            
            # 理论可发总电量
            re_avail_expr = 0.0
            for res_type in ["wind", "pv"]:
                for farm in zone.get(res_type, {}).get("farms", []):
                    available_t = farm["timeseries"]["available_t"]
                    for t in range(T):
                        re_avail_expr = re_avail_expr + available_t[t] * dt
            
            # 实际消纳总电量 (即实际出力)
            re_act_expr = 0.0
            for res_type in ["wind", "pv"]:
                P_act = model.get_var(f"P_{res_type}_act")
                for farm in zone.get(res_type, {}).get("farms", []):
                    for t in range(T):
                        re_act_expr = re_act_expr + P_act[farm["uid"], t] * dt

            # 约束：实际 / 理论 >= 目标
            # 即：实际 - 目标 * 理论 >= 0
            model.add_constr(
                re_act_expr - re_target * re_avail_expr >= 0,
                name=f"re_utilization_{zone_id}"
            )

    # ─────────────────────────────────────────────────────────────────────────────
    # 3. 旋转备用容量约束 (周级)
    # ─────────────────────────────────────────────────────────────────────────────
    # PDF 2.7.4：总备用 >= (K_adj - 1) * 周最大负荷；冷备用 >= 冷备用率 * 周最大负荷。
    # 为简化并兼顾模型完整，此处基于周的最大负荷直接计算备用需求。
    # 这里建立各分区每周的热备用和冷备用汇总约束。
    # 惩罚式软约束（MATLAB 3.18：R_shortage≤需求封顶、实际备用+R_shortage≥需求，
    # 不足量按单价×Δt 计费进目标），物理备用仍全额参与功率平衡。

    hot_short_price = sys_st["hot_reserve_shortage_cost_wan_yuan_per_wan_kw_h"]
    cold_short_price = sys_st["cold_reserve_shortage_cost_wan_yuan_per_wan_kw_h"]
    reserve_shortage_cost = 0.0

    for zone in all_zones_data.get("zones", []):
        zone_id = zone["zone_id"]
        res_req = zone.get("reserve_requirement", {})
        hot_ratio = res_req.get("static", {}).get("hot_ratio", 0.0)
        cold_ratio = res_req.get("static", {}).get("cold_ratio", 0.0)
        # weekly_max_load = res_req.get("timeseries", {}).get("weekly_max_load_wan_kw", [])  # 2026-11-10 选A（MATLAB L814-821）：周峰值改代码自算，weekly_max_load_wan_kw 输入键废除

        # if len(weekly_max_load) == 0:
        #     continue
        if not hot_ratio and not cold_ratio:
            continue

        # 周峰值自算：本区负荷曲线逐周取 max（与功率平衡共用同一负荷数据）
        load_t = zone["load"]["timeseries"]["p_load_wan_kw_t"]

        # 备用不足容量变量（万千瓦，键 (zone_id,t)，MATLAB R_hot_shortage/R_cold_shortage）：
        # lb=0 替代 MATLAB 的 0≤R_shortage 约束；正单价下最优解缺口=max(需求-已安排备用,0)
        R_short_hot = model.add_var("R_short_hot_sys", index_set=[(zone_id, t) for t in range(T)],
                                    lb=0.0, ub=float('inf'), vtype='C')
        R_short_cold = model.add_var("R_short_cold_sys", index_set=[(zone_id, t) for t in range(T)],
                                     lb=0.0, ub=float('inf'), vtype='C')
            
        # 定义辅助字典，用于统计各周的热备用和冷备用
        # 假设一年 53 周，每周 168 小时，最后一周可能不满
        weeks = []
        for w in range(53):
            start_t = w * 168
            end_t = min(start_t + 168, T)
            if start_t < T:
                weeks.append((start_t, end_t))
                
        for w_idx, (start_t, end_t) in enumerate(weeks):
            # if w_idx >= len(weekly_max_load):
            #     break
            # max_load_w = weekly_max_load[w_idx]
            max_load_w = max(load_t[start_t:end_t])  # 本周负荷峰值（万kW）
            
            # ─────────────────────────────────────────────────────────────────────────────
            # 2.2 系统备用容量需求：包含总备用、热备用（煤电和气电）和冷备用（煤电和气电）
            # ─────────────────────────────────────────────────────────────────────────────
            req_hot = hot_ratio * max_load_w if hot_ratio else 0.0
            req_cold = cold_ratio * max_load_w if cold_ratio else 0.0

            for t in range(start_t, end_t):

                # 汇总热备用：煤电、气电的 R_hot 变量（机组层已约束上限 P+R≤P_max·u ）
                hot_res_expr = 0.0
                R_hot_coal = model.get_var("R_hot_coal")
                for unit in zone.get("coal", {}).get("units", []):
                    hot_res_expr = hot_res_expr + R_hot_coal[unit["uid"], t]

                # 气电热备用直接汇总机组层 R_hot_gas，其上限已由 P_gas+R_hot_gas ≤ P_max·u_gas 限定
                gas_units = zone.get("gas", {}).get("units", [])
                if gas_units:
                    R_hot_gas = model.get_var("R_hot_gas")
                    for unit in gas_units:
                        hot_res_expr = hot_res_expr + R_hot_gas[unit["uid"], t]

                # 库容式水电热备用
                hydro_units = zone.get("hydro", {}).get("units", [])
                if hydro_units:
                    R_hydro = model.get_var("R_hydro")
                    for unit in hydro_units:
                        hot_res_expr = hot_res_expr + R_hydro[unit["uid"], t]

                # 储能热备用使用各储能模型内已受功率和能量约束的备用变量
                battery_units = zone.get("battery", {}).get("units", [])
                if battery_units:
                    R_bat_hot = model.get_var("R_bat_hot")
                    for unit in battery_units:
                        hot_res_expr = hot_res_expr + R_bat_hot[unit["uid"], t]

                pumped_hydro_units = zone.get("pumped_hydro", {}).get("units", [])
                if pumped_hydro_units:
                    R_ps_hot = model.get_var("R_ps_hot")
                    for unit in pumped_hydro_units:
                        hot_res_expr = hot_res_expr + R_ps_hot[unit["uid"], t]

                # 汇总冷备用：煤电、气电的 R_cold 变量（机组层已排除在线与检修）
                cold_res_expr = 0.0
                R_cold_coal = model.get_var("R_cold_coal")
                for unit in zone.get("coal", {}).get("units", []):
                    cold_res_expr = cold_res_expr + R_cold_coal[unit["uid"], t]
                
                if gas_units:
                    R_cold_gas = model.get_var("R_cold_gas")
                    for unit in gas_units:
                        cold_res_expr = cold_res_expr + R_cold_gas[unit["uid"], t]

                # 全局备用约束考虑惩罚系数 2.1.7
                # 备用约束：每一周的备用必须大于等于
                # (周负荷-实际备用)*惩罚系数
                # model.add_constr(hot_res_expr >= req_hot, name=f"sys_res_hot_{zone_id}_{w_idx}_{t}") # Math: 系统热备用容量约束 \quad \sum_{i} R^{hot}_{i,t}\ \ge\ D^{hot}_{p,w}=r^{hot}_{p}\cdot L^{max}_{p,w},\ \forall t\in w（热备用（旋转备用）：在线机组（煤电、气电、库容水电、抽蓄、电池）提供，同一周内各时段统一热备用下限；Word 段1122 原式）
                # model.add_constr(cold_res_expr >= req_cold, name=f"sys_res_cold_{zone_id}_{w_idx}_{t}") # Math: 系统冷备用容量约束 \quad \sum_{i\in煤电} R^{cold}_{i,t}+\sum_{i\in气电} R^{cold}_{i,t}\ \ge\ D^{cold}_{p,w}=r^{cold}_{p}\cdot L^{max}_{p,w},\ \forall t\in w（冷备用仅由煤电、气电提供；Word 段1130 原式）
                # 以上硬约束 2026-11-10 改惩罚式软约束（用户定，MATLAB L1475-1478）：缺口封顶+软下限，缺多少罚多少

                # 备用不足缺口封顶：缺口 ≤ 需求（MATLAB R_shortage≤HotReserveRequired）
                model.add_constr(R_short_hot[(zone_id, t)] <= req_hot, name=f"sys_short_hot_{zone_id}_{w_idx}_{t}")
                model.add_constr(R_short_cold[(zone_id, t)] <= req_cold, name=f"sys_short_cold_{zone_id}_{w_idx}_{t}")

                # 软备用下限：实际备用 + 缺口 ≥ 需求（MATLAB R_province+R_shortage≥Required）
                model.add_constr(hot_res_expr + R_short_hot[(zone_id, t)] >= req_hot, name=f"sys_res_hot_{zone_id}_{w_idx}_{t}") # Math: 系统热备用容量约束（软） \quad \sum_{i} R^{hot}_{i,t}+R^{short}_{p,t}\ \ge\ D^{hot}_{p,w}=r^{hot}_{p}\cdot L^{max}_{p,w},\ \forall t\in w（热备用：在线机组提供+不足量惩罚；Word 段1122 原式+MATLAB L1477 软化）
                model.add_constr(cold_res_expr + R_short_cold[(zone_id, t)] >= req_cold, name=f"sys_res_cold_{zone_id}_{w_idx}_{t}") # Math: 系统冷备用容量约束（软） \quad \sum_{i\in煤电} R^{cold}_{i,t}+\sum_{i\in气电} R^{cold}_{i,t}+R^{short,cold}_{p,t}\ \ge\ D^{cold}_{p,w}=r^{cold}_{p}\cdot L^{max}_{p,w},\ \forall t\in w（冷备用仅煤电、气电提供+不足量惩罚；Word 段1130 原式+MATLAB L1478 软化）

                # 备用不足惩罚成本（MATLAB L1580-1582：c·Δt·Σ缺口，万元）
                reserve_shortage_cost = reserve_shortage_cost + (
                    hot_short_price * R_short_hot[(zone_id, t)]
                    + cold_short_price * R_short_cold[(zone_id, t)]
                ) * dt

    return reserve_shortage_cost

