# src/psopt/models/system.py
"""
系统级约束构建模块。
对应 PDF 2.7.2, 2.7.3, 2.7.4 节。
包含：碳排放总量约束、新能源利用率约束、周级旋转备用需求约束。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_system_constraints(model: Model, sys_data: dict, all_zones_data: dict):
    """
    构建跨分区的系统级约束。
    """
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    sys_st = sys_data["system"]["static"]
    
    # ==================== 1. 碳排放总量约束 ====================
    # 仅考虑煤电与气电的 CO2 排放
    total_co2_expr = 0.0
    co2_cap = sys_st.get("co2_emission_cap_t", None)
    
    for zone in all_zones_data.get("zones", []):
        # 煤电排放
        P_coal = model.get_var("P_coal")
        for unit in zone.get("coal", {}).get("units", []):
            factor = unit["static"].get("co2_factor_t_per_wan_kwh", 0.0)
            for t in range(T):
                total_co2_expr = total_co2_expr + P_coal[unit["uid"], t] * dt * factor
                
        # 气电排放
        P_gas = model.get_var("P_gas")
        for unit in zone.get("gas", {}).get("units", []):
            factor = unit["static"].get("co2_factor_t_per_wan_kwh", 0.0)
            for t in range(T):
                total_co2_expr = total_co2_expr + P_gas[unit["uid"], t] * dt * factor

    if co2_cap is not None:
        model.add_constr(total_co2_expr <= co2_cap, name="system_co2_cap")

    # ==================== 2. 新能源利用率约束 (省级) ====================
    re_target = sys_st.get("re_utilization_target", None)
    if re_target is not None and re_target > 0:
        for zone in all_zones_data.get("zones", []):
            zone_id = zone["zone_id"]
            
            # 理论可发总电量
            re_avail_expr = 0.0
            for res_type in ["wind", "pv"]:
                for farm in zone.get(res_type, {}).get("farms", []):
                    p_nom = farm["p_nom_wan_kw"]
                    avail_pu = farm["timeseries"]["available_pu_t"]
                    for t in range(T):
                        re_avail_expr = re_avail_expr + p_nom * avail_pu[t] * dt
            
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

    # ==================== 3. 旋转备用容量约束 (周级) ====================
    # PDF 2.7.4：总备用 >= (K_adj - 1) * 周最大负荷；冷备用 >= 冷备用率 * 周最大负荷。
    # 为简化并兼顾模型完整，此处基于周的最大负荷直接计算备用需求。
    # 这里建立各分区每周的热备用和冷备用汇总约束。
    
    for zone in all_zones_data.get("zones", []):
        zone_id = zone["zone_id"]
        res_req = zone.get("reserve_requirement", {})
        hot_ratio = res_req.get("static", {}).get("hot_ratio", 0.0)
        cold_ratio = res_req.get("static", {}).get("cold_ratio", 0.0)
        weekly_max_load = res_req.get("timeseries", {}).get("weekly_max_load_wan_kw", [])
        
        if len(weekly_max_load) == 0:
            continue
            
        # 定义辅助字典，用于统计各周的热备用和冷备用
        # 假设一年 53 周，每周 168 小时，最后一周可能不满
        weeks = []
        for w in range(53):
            start_t = w * 168
            end_t = min(start_t + 168, T)
            if start_t < T:
                weeks.append((start_t, end_t))
                
        for w_idx, (start_t, end_t) in enumerate(weeks):
            if w_idx >= len(weekly_max_load):
                break
            max_load_w = weekly_max_load[w_idx]
            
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

                # 气电热备用（同煤电，待修改）
                P_gas = model.get_var("P_gas")
                u_gas = model.get_var("u_gas")
                for unit in zone.get("gas", {}).get("units", []):
                    p_nom = unit["p_nom_wan_kw"]
                    p_max = p_nom * (1 - unit["static"]["p_max_derate_ratio_nonheating"])
                    hot_res_expr = hot_res_expr + p_max * u_gas[unit["uid"], t] - P_gas[unit["uid"], t]

                # 汇总冷备用：煤电、期待你的 R_cold 变量（机组层已排除在线与检修）
                cold_res_expr = 0.0
                R_cold_coal = model.get_var("R_cold_coal")
                for unit in zone.get("coal", {}).get("units", []):
                    cold_res_expr = cold_res_expr + R_cold_coal[unit["uid"], t]
                
                # 气电冷备用（同煤电，待修改）
                for unit in zone.get("gas", {}).get("units", []):
                    p_nom = unit["p_nom_wan_kw"]
                    cold_res_expr = cold_res_expr + p_nom * (1 - u_gas[unit["uid"], t])

                model.add_constr(hot_res_expr >= req_hot, name=f"sys_res_hot_{zone_id}_{w_idx}_{t}") # Math: 系统热备用容量约束 \quad \sum_{i} R^{hot}_{i,t}\ \ge\ D^{hot}_{p,w}=r^{hot}_{p}\cdot L^{max}_{p,w},\ \forall t\in w（热备用（旋转备用）：在线机组（煤电、气电、库容水电、抽蓄、电池）提供，同一周内各时段统一热备用下限；Word 段1122 原式）
                model.add_constr(cold_res_expr >= req_cold, name=f"sys_res_cold_{zone_id}_{w_idx}_{t}") # Math: 系统冷备用容量约束 \quad \sum_{i\in煤电} R^{cold}_{i,t}+\sum_{i\in气电} R^{cold}_{i,t}\ \ge\ D^{cold}_{p,w}=r^{cold}_{p}\cdot L^{max}_{p,w},\ \forall t\in w（冷备用仅由煤电、气电提供；Word 段1130 原式）

