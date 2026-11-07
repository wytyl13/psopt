#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:25
@Author  : weiyutao
@File    : csp.py

光热电站运行模型，对应模型文档 2.4.2 节。
"""


from ..core.expr import Expr
from ..core.model import Model


def build_csp(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建集热场、储热系统和汽轮机约束，返回光热运行成本。"""
    units = zone_data.get("csp", {}).get("units", [])
    if not units:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    idx = [(unit["uid"], t) for unit in units for t in range(T)]

    # 连续变量
    P = model.add_var("P_csp", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    Q_pg = model.add_var("Q_csp_ps", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    Q_in = model.add_var("Q_csp_in", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    Q_out = model.add_var("Q_csp_out", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    Q_curt = model.add_var("Q_csp_curt", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    E = model.add_var("E_csp_hs", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")

    # 0-1 状态变量
    u_ch = model.add_var("u_csp_ch", index_set=idx, lb=0.0, ub=1.0, vtype="B")
    u_dis = model.add_var("u_csp_dis", index_set=idx, lb=0.0, ub=1.0, vtype="B")
    u = model.add_var("u_csp_sp", index_set=idx, lb=0.0, ub=1.0, vtype="B")
    y_st = model.add_var("y_st_csp", index_set=idx, lb=0.0, ub=1.0, vtype="B")
    y_sd = model.add_var("y_sd_csp", index_set=idx, lb=0.0, ub=1.0, vtype="B")

    total_cost = 0.0

    for unit in units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        dni = unit["timeseries"]["dni_w_per_m2_t"]

        eta_power = st["thermal_to_power_efficiency"]
        eta_in = st["tes_charge_efficiency"]
        eta_out = st["tes_discharge_efficiency"]
        E_min = st["tes_capacity_wan_kwh"] * st["tes_soc_min"]
        E_max = st["tes_capacity_wan_kwh"] * st["tes_soc_max"]
        E_ini = (E_min + E_max) / 2.0
        retention = (1.0 - st["tes_heat_loss_per_h"]) ** dt
        p_min = p_nom * st["turbine_p_min_ratio"]
        ramp_up = st["ramp_up_wan_kw_per_h"] * dt
        ramp_down = st["ramp_down_wan_kw_per_h"] * dt

        # 固定运行维护成本
        total_cost += st["fom_wan_yuan_per_wan_kw_year"] * p_nom

        for t in range(T):
            # 集热场约束
            Q_sf = st["solar_multiple"] * p_nom / eta_power * dni[t] / st["dni_ref_w_per_m2"]
            E_prev = E_ini if t == 0 else E[uid, t - 1]
            u_prev = 0 if t == 0 else u[uid, t - 1]

            # 储热平衡约束
            model.add_constr(E[uid, t] == E_prev * retention + eta_in * Q_in[uid, t] * dt - Q_out[uid, t] / eta_out * dt, name=f"csp_storage_balance_{uid}_{t}")

            # 储热量下限约束
            model.add_constr(E[uid, t] >= E_min, name=f"csp_storage_min_{uid}_{t}")

            # 储热量上限约束
            model.add_constr(E[uid, t] <= E_max, name=f"csp_storage_max_{uid}_{t}")

            # 最大充热功率约束
            model.add_constr(Q_in[uid, t] <= st["tes_charge_max_wan_kw"] * u_ch[uid, t], name=f"csp_charge_max_{uid}_{t}")

            # 最大放热功率约束
            model.add_constr(Q_out[uid, t] <= st["tes_discharge_max_wan_kw"] * u_dis[uid, t], name=f"csp_discharge_max_{uid}_{t}")

            # 充放热互斥约束
            model.add_constr(u_ch[uid, t] + u_dis[uid, t] <= 1, name=f"csp_charge_discharge_mutex_{uid}_{t}")

            # 进入汽轮机的热功率平衡约束
            model.add_constr(Q_pg[uid, t] == Q_sf - Q_curt[uid, t] - Q_in[uid, t] + Q_out[uid, t], name=f"csp_heat_balance_{uid}_{t}")

            # 热电转换约束
            model.add_constr(P[uid, t] == eta_power * Q_pg[uid, t], name=f"csp_power_conversion_{uid}_{t}")

            # 汽轮机启停状态转换约束
            model.add_constr(u[uid, t] - u_prev == y_st[uid, t] - y_sd[uid, t], name=f"csp_unit_commitment_{uid}_{t}")

            # 启停互斥约束
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"csp_start_stop_mutex_{uid}_{t}")

            # 汽轮机最小稳定出力约束
            model.add_constr(P[uid, t] >= p_min * u[uid, t], name=f"csp_power_min_{uid}_{t}")

            # 汽轮机最大技术出力约束
            model.add_constr(P[uid, t] <= p_nom * u[uid, t], name=f"csp_power_max_{uid}_{t}")

            if t == 0:
                # 期初启动爬坡约束
                model.add_constr(P[uid, t] <= ramp_up * y_st[uid, t], name=f"csp_initial_ramp_up_{uid}_{t}")
            else:
                # 向上爬坡约束
                model.add_constr(P[uid, t] - P[uid, t - 1] <= ramp_up * u[uid, t - 1] + ramp_up * y_st[uid, t], name=f"csp_ramp_up_{uid}_{t}")

                # 向下爬坡约束
                model.add_constr(P[uid, t - 1] - P[uid, t] <= ramp_down * u[uid, t] + ramp_down * y_sd[uid, t], name=f"csp_ramp_down_{uid}_{t}")

            # 可变运行维护成本
            total_cost += st["vom_wan_yuan_per_wan_kwh"] * P[uid, t] * dt

        # 首末储热量一致约束
        model.add_constr(E[uid, T - 1] == E_ini, name=f"csp_storage_cycle_{uid}")

    return total_cost