#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:25
@Author  : niyilong and zhaotianhe
@File    : re_integrated.py

新能源一体化运行模型构建模块。
对应 PDF 2.3.3 节。
包含：站内风光出力分配、储能仅限站内充电约束、对外净出力约束。
"""

from ..core.model import Model
from ..core.expr import Expr

def build_re_integrated(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    stations = zone_data.get("re_integrated", {}).get("stations", [])
    if not stations:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    # 风光抽在 DataValidator 中拦截，后续在此增加对应构建分支。
    battery_stations = [s for s in stations if s["type"] == "wind_pv_battery"]
    uids = [s["uid"] for s in battery_stations]

    # 站内风电/光伏的对外输出与充电分配
    P_wind_out = model.add_var("P_fr_wind_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_wind_ch = model.add_var("P_fr_wind_ch", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_wind_curt = model.add_var("P_fr_wind_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    
    P_pv_out = model.add_var("P_fr_pv_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_pv_ch = model.add_var("P_fr_pv_ch", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_pv_curt = model.add_var("P_fr_pv_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    # 站内电化学储能
    P_es_c = model.add_var("P_fr_es_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_es_d = model.add_var("P_fr_es_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    E_es = model.add_var("E_fr_es", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    u_es_c = model.add_var("u_fr_es_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    u_es_d = model.add_var("u_fr_es_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    # 对外净出力
    P_out = model.add_var("P_fr_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    total_cost = 0.0

    for st_data in battery_stations:
        uid = st_data["uid"]
        wind = st_data["wind"]
        pv = st_data["pv"]
        bat = st_data["battery"]
        p_bat = bat["power_wan_kw"]
        e_bat = bat["energy_wan_kwh"]
        initial_energy = e_bat * bat["soc_min"]
        retention = (1 - bat["self_discharge_per_h"]) ** dt

        # 固定运维成本
        total_cost = total_cost + wind["om_wan_yuan_per_wan_kw_year"] * wind["p_nom_wan_kw"]
        total_cost = total_cost + pv["om_wan_yuan_per_wan_kw_year"] * pv["p_nom_wan_kw"]
        capex = (
            p_bat * bat["capex_power_wan_yuan_per_wan_kw"]
            + e_bat * bat["capex_energy_wan_yuan_per_wan_kwh"]
        )
        total_cost = total_cost + capex * bat["om_ratio_per_year"]
        degradation_cost = capex * bat["replacement_factor"] / (2 * e_bat * bat["cycle_life"])

        for t in range(T):
            # 风电分配
            w_avail = wind["available_t"][t]
            model.add_constr(P_wind_out[uid, t] + P_wind_ch[uid, t] + P_wind_curt[uid, t] == w_avail, name=f"fr_w_bal_{uid}_{t}")
            
            # 光伏分配
            pv_avail = pv["available_t"][t]
            model.add_constr(P_pv_out[uid, t] + P_pv_ch[uid, t] + P_pv_curt[uid, t] == pv_avail, name=f"fr_pv_bal_{uid}_{t}")

            # 储能充电只能来自风光
            model.add_constr(P_es_c[uid, t] == P_wind_ch[uid, t] + P_pv_ch[uid, t], name=f"fr_charge_src_{uid}_{t}")

            # 储能功率限制
            model.add_constr(P_es_c[uid, t] <= p_bat * u_es_c[uid, t], name=f"fr_ch_max_{uid}_{t}")
            model.add_constr(P_es_d[uid, t] <= p_bat * u_es_d[uid, t], name=f"fr_dis_max_{uid}_{t}")
            model.add_constr(u_es_c[uid, t] + u_es_d[uid, t] <= 1, name=f"fr_ch_dis_mutex_{uid}_{t}")

            # 储能 SOC 平衡
            if t == 0:
                previous_energy = initial_energy
            else:
                previous_energy = E_es[uid, t-1]
            model.add_constr(
                E_es[uid, t] == previous_energy * retention
                + P_es_c[uid, t] * bat["eta_charge"] * dt
                - P_es_d[uid, t] * dt / bat["eta_discharge"],
                name=f"fr_soc_bal_{uid}_{t}"
            )
            
            # SOC 上下限
            model.add_constr(E_es[uid, t] >= initial_energy, name=f"fr_soc_min_{uid}_{t}")
            model.add_constr(E_es[uid, t] <= e_bat * bat["soc_max"], name=f"fr_soc_max_{uid}_{t}")

            # 对外出力 = 风电直送 + 光伏直送 + 储能放电
            model.add_constr(P_out[uid, t] == P_wind_out[uid, t] + P_pv_out[uid, t] + P_es_d[uid, t], name=f"fr_out_bal_{uid}_{t}")
            
            # 变动成本
            total_cost = total_cost + (
                P_wind_curt[uid, t] * wind["curtail_penalty_wan_yuan_per_wan_kwh"]
                + P_pv_curt[uid, t] * pv["curtail_penalty_wan_yuan_per_wan_kwh"]
                + (P_es_c[uid, t] + P_es_d[uid, t]) * degradation_cost
            ) * dt

        # 调度周期末储能量恢复至初始水平。
        model.add_constr(E_es[uid, T-1] == initial_energy, name=f"fr_soc_final_{uid}")

    return total_cost