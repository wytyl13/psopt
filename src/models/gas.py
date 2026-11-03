# src/psopt/models/gas.py
"""
气电运行模型构建模块。
对应 PDF 2.1.2 节。
包含：启停逻辑、出力上下限（考虑供暖期）、爬坡、最小启停时间、线性燃料成本、排放成本等。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_gas(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """
    构建气电约束与成本，返回成本表达式。
    """
    gas_units = zone_data.get("gas", {}).get("units", [])
    if not gas_units:
        return 0.0

    T = sys_data["system"]["periods"]
    is_heating_t = sys_data["system"]["timeseries"]["is_heating_t"]
    
    uids = [u["uid"] for u in gas_units]
    
    # ==================== 1. 定义变量 ====================
    P = model.add_var("P_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    u = model.add_var("u_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_st = model.add_var("y_st_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_sd = model.add_var("y_sd_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    total_cost = 0.0

    # ==================== 2. 遍历机组构建约束与成本 ====================
    for unit in gas_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        ts = unit["timeseries"]
        maintenance_t = ts["maintenance_t"]

        ramp_up = st["ramp_up_wan_kw_per_h"]
        ramp_down = st["ramp_down_wan_kw_per_h"]
        min_up_h = int(st["min_up_h"])
        min_down_h = int(st["min_down_h"])
        startup_cost = st["startup_cost_wan_yuan"]
        shutdown_cost = st["shutdown_cost_wan_yuan"]
        
        # 气电燃料成本是线性的
        fuel_cost_unit = st.get("fuel_cost_wan_yuan_per_wan_kwh", 0.0)
        
        # 环境成本系数 (CO2)
        co2_cost = st.get("co2_factor_t_per_wan_kwh", 0.0) * st.get("co2_price_yuan_per_t", 0.0)
        total_env_cost_per_mwh = co2_cost / 10.0

        # 固定运维成本（全年只计算一次）
        fom = st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
        total_cost = total_cost + fom

        for t in range(T):
            # --- 约束1：启停逻辑 ---
            if t == 0:
                model.add_constr(u[uid, t] - 0 == y_st[uid, t] - y_sd[uid, t], name=f"gas_logic_{uid}_{t}")
            else:
                model.add_constr(u[uid, t] - u[uid, t-1] == y_st[uid, t] - y_sd[uid, t], name=f"gas_logic_{uid}_{t}")
            
            # --- 约束2：启停互斥 ---
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"gas_mutex_{uid}_{t}")

            # --- 约束3：计划检修约束 ---
            if maintenance_t[t] == 1:
                model.add_constr(u[uid, t] == 0, name=f"gas_maint_{uid}_{t}")

            # --- 约束4：出力上下限 (考虑供暖期) ---
            h = is_heating_t[t]
            p_min_ratio = h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]
            p_max_derate = h * st["p_max_derate_ratio_heating"] + (1 - h) * st["p_max_derate_ratio_nonheating"]
            
            P_min = p_nom * p_min_ratio
            P_max = p_nom * (1.0 - p_max_derate)
            
            model.add_constr(P[uid, t] >= P_min * u[uid, t], name=f"gas_pmin_{uid}_{t}")
            model.add_constr(P[uid, t] <= P_max * u[uid, t], name=f"gas_pmax_{uid}_{t}")

            # --- 约束5：爬坡约束 ---
            if t > 0:
                model.add_constr(P[uid, t] - P[uid, t-1] <= ramp_up * u[uid, t-1] + P_max * y_st[uid, t], name=f"gas_ramp_up_{uid}_{t}")
                model.add_constr(P[uid, t-1] - P[uid, t] <= ramp_down * u[uid, t] + P_max * y_sd[uid, t], name=f"gas_ramp_down_{uid}_{t}")

            # --- 目标成本累加 ---
            total_cost = total_cost + startup_cost * y_st[uid, t] + shutdown_cost * y_sd[uid, t]
            fuel_cost_t = fuel_cost_unit * P[uid, t]
            env_cost_t = total_env_cost_per_mwh * P[uid, t] * 1.0
            
            total_cost = total_cost + fuel_cost_t + env_cost_t

        # --- 补充实现：最小连续开停机 ---
        for t in range(T):
            if t + min_up_h <= T:
                sum_u = 0.0
                for tau in range(t, t + min_up_h):
                    sum_u = sum_u + u[uid, tau]
                model.add_constr(sum_u >= min_up_h * y_st[uid, t], name=f"gas_min_up_{uid}_{t}")
            
            if t + min_down_h <= T:
                sum_1_minus_u = 0.0
                for tau in range(t, t + min_down_h):
                    sum_1_minus_u = sum_1_minus_u + (1 - u[uid, tau])
                model.add_constr(sum_1_minus_u >= min_down_h * y_sd[uid, t], name=f"gas_min_down_{uid}_{t}")

    return total_cost
