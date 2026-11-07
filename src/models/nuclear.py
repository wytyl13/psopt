#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:29
@Author  : weiyutao
@File    : nuclear.py

核电基础连续出力模型，对应《全部模型汇总-1103》2.2.4.1 节。
"""


from ..core.model import Model
from ..core.expr import Expr

def build_nuclear(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建核电连续出力变量、运行约束和成本目标项。"""
    nuc_units = zone_data.get("nuclear", {}).get("units", [])
    if not nuc_units:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    uids = [u["uid"] for u in nuc_units]

    # ==================== 1. 模型变量 ====================
	    # 【连续变量：核电出力】P_{i,t} >= 0
    # 含义：核电机组 i 在时段 t 的实际有功出力，单位为万千瓦。
    P = model.add_var(
        "P_nuc", [(uid, t) for uid in uids for t in range(T)],
        lb=0.0, ub=float("inf"), vtype="C"
    )

	    # 【连续变量：可运行状态】0 <= u_{i,t} <= 1
	    # 含义：u=1 表示机组可运行，u=0 表示机组检修停运。该值由检修计划约束固定，
    #       不是待优化的启停决策，因此使用连续变量，不进入五阶段策略的整数变量集合。
    u = model.add_var(
        "u_nuc", [(uid, t) for uid in uids for t in range(T)],
        lb=0.0, ub=1.0, vtype="C"
    )

    total_cost = 0.0

    for unit in nuc_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        maintenance_t = unit["timeseries"]["maintenance_t"]

        # ==================== 2. 机组参数 ====================
	        # 【派生参数：最小稳定出力】P_min_i = p_min_ratio_i * P_nom_i。
	        # 【派生参数：单时段爬坡限值】RU_i = ramp_up_i * dt，RD_i = ramp_down_i * dt。
        p_min = p_nom * st["p_min_ratio"]
        ramp_up = st["ramp_up_wan_kw_per_h"] * dt
        ramp_down = st["ramp_down_wan_kw_per_h"] * dt
        fuel_cost = st["fuel_cost_wan_yuan_per_wan_kwh"]

	        # 【目标函数：固定运维成本】C_fom_i = c_fom_i * P_nom_i。
        # 含义：固定运维成本只与装机容量有关，每台机组在目标函数中计取一次。
        total_cost += st["fom_wan_yuan_per_wan_kw_year"] * p_nom

	        # 【辅助参数：爬坡约束放松量】M_i = P_nom_i。
        # 含义：仅在检修开始或检修结束边界放松正常爬坡约束。
        M = p_nom

        # ==================== 3. 运行约束与变动成本 ====================
        for t in range(T):
            m_t = maintenance_t[t]

	            # 【约束1：检修状态约束】u_{i,t} = 1 - m_{i,t}。
	            # 含义：m=1 时机组检修，强制 u=0；m=0 时机组正常可运行，强制 u=1。
            model.add_constr(u[uid, t] == 1 - m_t, name=f"nuc_state_{uid}_{t}")

	            # 【约束2：连续出力上下限】P_min_i*u_{i,t} <= P_{i,t} <= P_nom_i*u_{i,t}。
            # 含义：正常运行时出力在最小稳定出力和额定容量之间连续调节；检修时出力为 0。
            model.add_constr(P[uid, t] >= p_min * u[uid, t], name=f"nuc_pmin_{uid}_{t}")
            model.add_constr(P[uid, t] <= p_nom * u[uid, t], name=f"nuc_pmax_{uid}_{t}")

            if t > 0:
                m_prev = maintenance_t[t - 1]
	                # 【约束3：向上爬坡约束】
                # P_{i,t}-P_{i,t-1} <= RU_i + M_i*(m_{i,t}+m_{i,t-1})。
                # 含义：相邻时段均正常运行时限制增出力速度；涉及检修边界时用大 M 放松。
                model.add_constr(
                    P[uid, t] - P[uid, t - 1] <= ramp_up + M * (m_t + m_prev),
                    name=f"nuc_ramp_up_{uid}_{t}"
                )

	                # 【约束4：向下爬坡约束】
                # P_{i,t-1}-P_{i,t} <= RD_i + M_i*(m_{i,t}+m_{i,t-1})。
                # 含义：相邻时段均正常运行时限制降出力速度；涉及检修边界时用大 M 放松。
                model.add_constr(
                    P[uid, t - 1] - P[uid, t] <= ramp_down + M * (m_t + m_prev),
                    name=f"nuc_ramp_down_{uid}_{t}"
                )

	            # 【目标函数：燃料发电成本】C_gen = sum_t(c_fuel_i * P_{i,t} * dt)。
            # 含义：各时段发电量 P*dt 乘以单位发电燃料成本后累加。
            total_cost += fuel_cost * P[uid, t] * dt

    return total_cost