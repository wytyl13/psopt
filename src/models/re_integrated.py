# src/psopt/models/re_integrated.py
"""
新能源一体化运行模型构建模块。
对应 PDF 2.3.3 节。
包含站内风光功率分配、两种充电模式、储能能量平衡与对外净出力。
"""
from ..core.model import Model
from ..core.expr import Expr, sum_exprs

def build_re_integrated(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    stations = zone_data.get("re_integrated", {}).get("stations", [])
    if not stations:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    uids = [s["uid"] for s in stations]
    station_hours = [(uid, t) for uid in uids for t in range(T)]

    # 站内风电/光伏的对外输出与充电分配
    P_wind_out = model.add_var("P_fr_wind_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_wind_ch = model.add_var("P_fr_wind_ch", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_wind_curt = model.add_var("P_fr_wind_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    
    P_pv_out = model.add_var("P_fr_pv_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_pv_ch = model.add_var("P_fr_pv_ch", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_pv_curt = model.add_var("P_fr_pv_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    # P_es_c 是总充电功率，P_grid_ch 是其中来自外部电网的部分。
    P_es_c = model.add_var("P_fr_es_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_grid_ch = model.add_var("P_fr_grid_ch", index_set=station_hours, lb=0.0)
    P_es_d = model.add_var("P_fr_es_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    # E_initial 对应期初 E_0，E_es[uid, t] 对应第 t 个调度时段结束时的能量。
    E_initial = model.add_var("E_fr_es_initial", index_set=uids, lb=0.0)
    E_es = model.add_var("E_fr_es", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    u_es_c = model.add_var("u_fr_es_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    u_es_d = model.add_var("u_fr_es_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    # 站级并网净功率，正值表示送电，负值表示从电网受电。
    P_out = model.add_var("P_fr_out", index_set=station_hours, lb=-float("inf"))

    total_cost = 0.0
    cost_items = []  # O(N²) 链式累加改列表收集，循环后 sum_exprs 二分合并（2026-11-22）

    for st_data in stations:
        uid = st_data["uid"]
        wind = st_data["wind"]
        pv = st_data["pv"]
        bat = st_data["battery"]
        p_bat = bat["power_wan_kw"]
        e_bat = bat["energy_wan_kwh"]
        e_min = e_bat * bat["soc_min"]
        e_max = e_bat * bat["soc_max"]
        initial_energy = E_initial[(uid,)]
        grid_charge_limit = p_bat if st_data["static"]["allow_grid_charge"] else 0.0
        retention = (1 - bat["self_discharge_per_h"]) ** dt

        # 期初库存参与优化，与各时段末库存共用容量边界 E_min ≤ E_0 ≤ E_max。
        model.add_constr(initial_energy >= e_min, name=f"fr_soc_initial_min_{uid}")
        model.add_constr(initial_energy <= e_max, name=f"fr_soc_initial_max_{uid}")

        # 固定运维成本（年度费用按本周期小时数折算，MATLAB fixedCostScale 口径，2026-11-11 同步方案 #6）
        cost_items.append(wind["om_wan_yuan_per_wan_kw_year"] * wind["p_nom_wan_kw"] * T / 8760)
        cost_items.append(pv["om_wan_yuan_per_wan_kw_year"] * pv["p_nom_wan_kw"] * T / 8760)
        capex = (
            p_bat * bat["capex_power_wan_yuan_per_wan_kw"]
            + e_bat * bat["capex_energy_wan_yuan_per_wan_kwh"]
        )
        cost_items.append(capex * bat["om_ratio_per_year"] * T / 8760) # Math: 电池年运维按周期折算（MATLAB trunc L1561-1563 C_fr_FOM 四项同乘 fixedCostScale；2026-11-12 补，#6 落地时此行漏折算）
        degradation_cost = capex * bat["replacement_factor"] / (2 * e_bat * bat["cycle_life"])

        for t in range(T):
            # 风电可用功率 = 风电直送 + 风电充电 + 弃风。
            w_avail = wind["available_t"][t]
            model.add_constr(P_wind_out[uid, t] + P_wind_ch[uid, t] + P_wind_curt[uid, t] == w_avail, name=f"fr_w_bal_{uid}_{t}")
            
            # 光伏可用功率 = 光伏直送 + 光伏充电 + 弃光。
            pv_avail = pv["available_t"][t]
            model.add_constr(P_pv_out[uid, t] + P_pv_ch[uid, t] + P_pv_curt[uid, t] == pv_avail, name=f"fr_pv_bal_{uid}_{t}")

            # P_charge = P_wind,ch + P_pv,ch + P_grid,ch。
            # 0 ≤ P_grid,ch ≤ 模式开关 × 额定充电功率。内部充电模式下 P_grid,ch = 0。
            model.add_constr(
                P_es_c[uid, t] == P_wind_ch[uid, t] + P_pv_ch[uid, t] + P_grid_ch[uid, t],
                name=f"fr_charge_src_{uid}_{t}",
            )
            model.add_constr(P_grid_ch[uid, t] <= grid_charge_limit, name=f"fr_grid_ch_max_{uid}_{t}")

            # 总充电和放电分别受各自状态限制，u_charge + u_discharge ≤ 1。
            model.add_constr(P_es_c[uid, t] <= p_bat * u_es_c[uid, t], name=f"fr_ch_max_{uid}_{t}")
            model.add_constr(P_es_d[uid, t] <= p_bat * u_es_d[uid, t], name=f"fr_dis_max_{uid}_{t}")
            model.add_constr(u_es_c[uid, t] + u_es_d[uid, t] <= 1, name=f"fr_ch_dis_mutex_{uid}_{t}")

            # E_t = E_prev × (1−自放电率)^Δt + η_ch × P_charge × Δt − P_discharge × Δt / η_dis。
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
            model.add_constr(E_es[uid, t] >= e_min, name=f"fr_soc_min_{uid}_{t}")
            model.add_constr(E_es[uid, t] <= e_max, name=f"fr_soc_max_{uid}_{t}")

            # P_net = P_wind,out + P_pv,out + P_discharge − P_grid,ch。
            # 直送功率已扣除站内充电，分区平衡只计入 P_net。
            model.add_constr(
                P_out[uid, t] == P_wind_out[uid, t] + P_pv_out[uid, t] + P_es_d[uid, t] - P_grid_ch[uid, t],
                name=f"fr_out_bal_{uid}_{t}",
            )
            
            # 变动成本
            cost_items.append((
                P_wind_curt[uid, t] * wind["curtail_penalty_wan_yuan_per_wan_kwh"]
                + P_pv_curt[uid, t] * pv["curtail_penalty_wan_yuan_per_wan_kwh"]
                + (P_es_c[uid, t] + P_es_d[uid, t]) * degradation_cost
            ) * dt)

        # 全周期首末库存守恒，E_T = E_0。
        model.add_constr(E_es[uid, T-1] == initial_energy, name=f"fr_soc_final_{uid}")

    total_cost = sum_exprs(cost_items)
    return total_cost
