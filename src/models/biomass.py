#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:27
@Author  : niyilong and zhaotianhe
@File    : biomass.py

生物质运行模型构建模块。
对应 Word《全部模型汇总-1103》2.2.1.3“生物质能运行模型”。
包含运行状态及启停逻辑、计划检修、出力上下限、最小连续开停机时间、年度发电量约束及运行成本；当前版本不设置爬坡约束。
"""


from ..core.model import Model
from ..core.expr import Expr

def build_biomass(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建生物质约束与成本，返回成本表达式。"""
    bio_units = zone_data.get("biomass", {}).get("units", [])
    if not bio_units:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    is_heating_t = sys_data["system"]["timeseries"]["is_heating_t"]
    uids = [u["uid"] for u in bio_units]

	    # ==================== 1. 定义变量（uid 唯一标识 Word 层级 p、r 下的机组 i，t 为调度时段） ====================
	    # Word 二（1）“运行状态及启停逻辑约束”：P_bio[uid,t] 对应 P^bio_{p,r,i,t}，表示生物质机组有功出力（万千瓦）。
    P = model.add_var("P_bio", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	    # Word 二（1）“运行状态及启停逻辑约束”：u_bio[uid,t] 对应 u^bio_{p,r,i,t}，1 表示运行，0 表示停机。
    u = model.add_var("u_bio", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	    # Word 二（1）“运行状态及启停逻辑约束”：y_st_bio[uid,t] 对应 y^{bio,st}_{p,r,i,t}，取 1 表示机组在时段 t 启动。
    y_st = model.add_var("y_st_bio", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	    # Word 二（1）“运行状态及启停逻辑约束”：y_sd_bio[uid,t] 对应 y^{bio,sd}_{p,r,i,t}，取 1 表示机组在时段 t 停机。
    y_sd = model.add_var("y_sd_bio", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    total_cost = 0.0

    # ==================== 2. 遍历机组构建约束与成本 ====================
    for unit in bio_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        maintenance_t = unit["timeseries"]["maintenance_t"]

        min_up_h = int(st["min_up_h"])
        min_down_h = int(st["min_down_h"])
        fuel_cost_unit = st["fuel_cost_wan_yuan_per_wan_kwh"]
        startup_cost = st["startup_cost_wan_yuan"]
        shutdown_cost = st["shutdown_cost_wan_yuan"]

        # 将亿千瓦时转为 万千瓦时 (1亿千瓦时 = 10000万千瓦时)
        annual_energy_max_wan_kwh = st["annual_energy_max_yi_kwh"] * 10000.0

	        # Word 三（2）“固定运行维护成本”：C_fom=c_fom*P_nom，按装机容量计取一次，不随时段重复累计。
        total_cost = total_cost + st["fom_wan_yuan_per_wan_kw_year"] * p_nom

        # 用于累加年度发电量
        annual_energy_expr = 0.0

        for t in range(T):
	            # Word 二（1）“运行状态及启停逻辑约束”：相邻时段满足 u_t-u_{t-1}=y_st_t-y_sd_t；JSON 无初始状态，首时段取 u_{-1}=0。
            u_prev = u[uid, t - 1] if t > 0 else 0
            model.add_constr(u[uid, t] - u_prev == y_st[uid, t] - y_sd[uid, t], name=f"bio_logic_{uid}_{t}")
	            # Word 二（1）“运行状态及启停逻辑约束”：同一时段不能同时启动和停机，满足 y_st_t+y_sd_t<=1。
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"bio_mutex_{uid}_{t}")

	            # Word 二（2）“计划检修状态输入约束”：运行状态服从已知检修计划，满足 u_t<=1-maintenance_t，检修时强制停机。
            model.add_constr(u[uid, t] <= 1 - maintenance_t[t], name=f"bio_maint_{uid}_{t}")

	            # Word 二（3）“出力上下限约束”：P_min,t=P_nom*p_min_ratio，P_max,t=P_nom*(1-p_max_derate_ratio)，并满足 P_min,t*u_t<=P_t<=P_max,t*u_t。
            h = is_heating_t[t]
            p_min_ratio = h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]
            p_max_derate = h * st["p_max_derate_ratio_heating"] + (1 - h) * st["p_max_derate_ratio_nonheating"]
            p_min = p_nom * p_min_ratio
            p_max = p_nom * (1 - p_max_derate)
            model.add_constr(P[uid, t] >= p_min * u[uid, t], name=f"bio_pmin_{uid}_{t}")
            model.add_constr(P[uid, t] <= p_max * u[uid, t], name=f"bio_pmax_{uid}_{t}")

            up_start = max(0, t - min_up_h + 1)
            down_start = max(0, t - min_down_h + 1)
	            # Word 二（4）“最小连续开机时间约束”：滚动窗口内满足 sum_{tau=max(0,t-T_up+1)}^t y_st_tau<=u_t。
            model.add_constr(sum(y_st[uid, tau] for tau in range(up_start, t + 1)) <= u[uid, t], name=f"bio_min_up_{uid}_{t}")
	            # Word 二（5）“最小连续停机时间约束”：滚动窗口内满足 sum_{tau=max(0,t-T_down+1)}^t y_sd_tau<=1-u_t。
            model.add_constr(sum(y_sd[uid, tau] for tau in range(down_start, t + 1)) <= 1 - u[uid, t], name=f"bio_min_down_{uid}_{t}")

	            # Word 三（1）“发电成本”：燃料发电成本为 C_gen=sum_t(fuel_cost*P_t*dt)。
            total_cost = total_cost + fuel_cost_unit * P[uid, t] * dt
	            # Word 三（3）“启停成本”：启停成本为 C_ss=sum_t(startup_cost*y_st_t+shutdown_cost*y_sd_t)。
            total_cost = total_cost + startup_cost * y_st[uid, t] + shutdown_cost * y_sd[uid, t]

            # 累加发电量 (万千瓦 * h = 万千瓦时)
            annual_energy_expr = annual_energy_expr + P[uid, t] * dt

	        # Word 二（6）“年度发电量约束”：受燃料供应总量限制，累计发电量满足 sum_t(P_t*dt)<=E_max。
        model.add_constr(
            annual_energy_expr <= annual_energy_max_wan_kwh,
            name=f"bio_annual_energy_{uid}"
        )

	    # Word 三“生物质发电运行成本”：C_bio=C_gen+C_fom+C_ss。
    return total_cost