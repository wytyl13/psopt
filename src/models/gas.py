#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:28
@Author  : niyilong and zhaotianhe
@File    : gas.py

气电运行模型构建模块。
对应 Word 2.2.1.2 节。
包含：启停逻辑、检修与供热强制开机、出力上下限、热冷备用、爬坡、最小启停时间及各项成本。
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
    dt = sys_data["system"]["timestep_h"]
    is_heating_t = sys_data["system"]["timeseries"]["is_heating_t"]

    uids = [u["uid"] for u in gas_units]

    # ==================== 1. 定义变量 ====================
	    # 变量：P[i,t]为气电机组出力（万kW），u[i,t]为运行状态，y_st[i,t]和y_sd[i,t]分别为启动、停机标识。
    P = model.add_var("P_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    u = model.add_var("u_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_st = model.add_var("y_st_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_sd = model.add_var("y_sd_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	    # 变量：R_hot[i,t]为在线机组可提供的热备用，R_cold[i,t]为停机且未检修机组可提供的冷备用（万kW）。
    R_hot = model.add_var("R_hot_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    R_cold = model.add_var("R_cold_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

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
        is_heat_supply = st.get("mode") == "联合"

	        # 数据字段名保持不变，实际含义为单位发电气耗q[i]（Nm³/万kWh）。
        gas_consumption_unit = st["fuel_cost_wan_yuan_per_wan_kwh"]
        gas_price = st["fuel_price_delivered_wan_yuan_per_nm3"]
        co2_factor_power = st["co2_factor_t_per_wan_kwh"]
        co2_price = st["co2_price_yuan_per_t"]
	        # 公式：γ_gas[i]=γ_power[i]/q[i]；含义：由单位发电排放因子和单位发电气耗推导单位天然气排放因子（tCO₂/Nm³）。
        co2_factor_gas = co2_factor_power / gas_consumption_unit

	        # 成本公式：C_FOM[i]=c_FOM[i]·P_nom[i]；含义：固定运维成本按额定容量全年计算一次（万元）。
        fom = st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
        total_cost = total_cost + fom

        for t in range(T):
	            # 约束1公式：u[i,t]-u[i,t-1]=y_st[i,t]-y_sd[i,t]；含义：运行状态的变化由启动和停机决定，初始时刻u[i,-1]=0。
            if t == 0:
                model.add_constr(u[uid, t] - 0 == y_st[uid, t] - y_sd[uid, t], name=f"gas_logic_{uid}_{t}")
            else:
                model.add_constr(u[uid, t] - u[uid, t-1] == y_st[uid, t] - y_sd[uid, t], name=f"gas_logic_{uid}_{t}")

	            # 约束2公式：y_st[i,t]+y_sd[i,t]≤1；含义：同一时段不允许同时启动和停机。
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"gas_mutex_{uid}_{t}")

	            # 约束3公式：u[i,t]≤1-m[i,t]；含义：计划检修时m[i,t]=1，机组必须停机。
            model.add_constr(u[uid, t] <= 1 - maintenance_t[t], name=f"gas_maint_{uid}_{t}")

            h = is_heating_t[t]
	            # 约束4公式：u[i,t]≥I(mode[i]=联合)·h[t]·(1-m[i,t])；含义：“联合”气电机组在供暖期且未检修时强制开机。
            if is_heat_supply and h == 1 and maintenance_t[t] == 0:
                model.add_constr(u[uid, t] >= 1, name=f"gas_heating_on_{uid}_{t}")

            # 参数公式：
            # P_min[i,t]=P_nom[i]·(h[t]·r_min,H[i]+(1-h[t])·r_min,N[i])，
            # P_max[i,t]=P_nom[i]·(1-h[t]·d_H[i]-(1-h[t])·d_N[i])
            # ；含义：供暖期与非供暖期分别取对应的最小出力率和受阻率。
            p_min_ratio = h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]
            p_max_derate = h * st["p_max_derate_ratio_heating"] + (1 - h) * st["p_max_derate_ratio_nonheating"]

            P_min = p_nom * p_min_ratio
            P_max = p_nom * (1.0 - p_max_derate)

	            # 约束5公式：P[i,t]≥P_min[i,t]·u[i,t]；含义：机组开机后出力不得低于最小技术出力。
            model.add_constr(P[uid, t] >= P_min * u[uid, t], name=f"gas_pmin_{uid}_{t}")
	            # 约束6公式：P[i,t]+R_hot[i,t]≤P_max[i,t]·u[i,t]；含义：实际出力与热备用之和不得超过机组当期最大可用出力。
            model.add_constr(P[uid, t] + R_hot[uid, t] <= P_max * u[uid, t], name=f"gas_pmax_{uid}_{t}")

	            # 约束7公式：R_cold[i,t]≤P_max[i,t]·(1-u[i,t])；含义：在线机组不提供冷备用。
            model.add_constr(R_cold[uid, t] <= P_max * (1 - u[uid, t]), name=f"gas_cold_offline_{uid}_{t}")
	            # 约束8公式：R_cold[i,t]≤P_max[i,t]·(1-m[i,t])；含义：检修机组不提供冷备用。
            model.add_constr(R_cold[uid, t] <= P_max * (1 - maintenance_t[t]), name=f"gas_cold_available_{uid}_{t}")

	            # 约束9公式：-RD[i]·Δt≤P[i,t]-P[i,t-1]≤RU[i]·Δt；
	            # 含义：JSON爬坡值为绝对速率（万kW/h），只乘时间步长，不乘额定容量，初始出力P[i,-1]=0。
            P_prev = 0 if t == 0 else P[uid, t-1]
            model.add_constr(P[uid, t] - P_prev <= ramp_up * dt, name=f"gas_ramp_up_{uid}_{t}")
            model.add_constr(P[uid, t] - P_prev >= -ramp_down * dt, name=f"gas_ramp_down_{uid}_{t}")

	            # 成本公式：C_su/sd[i,t]=c_su[i]·y_st[i,t]+c_sd[i]·y_sd[i,t]；
            # 含义：机组启动和停机时分别计入对应成本（万元）。
            total_cost = total_cost + startup_cost * y_st[uid, t] + shutdown_cost * y_sd[uid, t]
	            # 成本公式：Q_gas[i,t]=P[i,t]·Δt·q[i]，C_fuel[i,t]=Q_gas[i,t]·c_gas[i]；
            # 含义：发电量乘单位气耗得到耗气量，再乘天然气价格得到燃气成本（万元）。
            gas_consumption_t = P[uid, t] * dt * gas_consumption_unit
            fuel_cost_t = gas_consumption_t * gas_price
	            # 成本公式：C_CO2[i,t]=Q_gas[i,t]·γ_gas[i]·c_CO2[i]/10000；
	            # 含义：耗气量乘单位天然气排放因子得到CO₂排放量，再乘碳价并将元换算为万元。
            carbon_cost_t = gas_consumption_t * co2_factor_gas * co2_price / 10000.0
            total_cost = total_cost + fuel_cost_t + carbon_cost_t

	        # 约束10公式：Σ_{τ=max(0,t-T_up[i]+1)}^t y_st[i,τ]≤u[i,t]；含义：最近T_up[i]个时段内发生过启动时，机组在t时刻必须保持开机。
        for t in range(T):
            sum_y_st = 0.0
            for tau in range(max(0, t - min_up_h + 1), t + 1):
                sum_y_st = sum_y_st + y_st[uid, tau]
            model.add_constr(sum_y_st <= u[uid, t], name=f"gas_min_up_{uid}_{t}")

	            # 约束11公式：Σ_{τ=max(0,t-T_down[i]+1)}^t y_sd[i,τ]≤1-u[i,t]；
	            # 含义：最近T_down[i]个时段内发生过停机时，机组在t时刻必须保持停机。
            sum_y_sd = 0.0
            for tau in range(max(0, t - min_down_h + 1), t + 1):
                sum_y_sd = sum_y_sd + y_sd[uid, tau]
            model.add_constr(sum_y_sd <= 1 - u[uid, t], name=f"gas_min_down_{uid}_{t}")

    return total_cost