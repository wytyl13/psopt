# src/psopt/models/biomass.py
"""
生物质运行模型构建模块。
对应 synergy_hainan_30_quick_gurobi_trunc.m 的生物质模型。
包含期初状态、启停、供暖必开、计划检修、出力边界、本期发电量预算和运行成本。
"""

from ..core.model import Model
from ..core.expr import Expr

def build_biomass(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建生物质约束与成本，返回成本表达式。"""
    biomass = zone_data.get("biomass", {})
    bio_units = biomass.get("units", [])
    if not bio_units:
        return 0.0

    system = sys_data["system"]
    T = system["periods"]
    dt = system["timestep_h"]
    is_heating_t = biomass.get("is_heating_t", system.get("timeseries", {}).get("is_heating_t"))
    reference_hours = system.get("static", {}).get("fixed_cost_reference_hours", 8760)
    # 固定运维折算比例 α = T × Δt / H_ref，其中 H_ref 为基准小时数。
    fixed_cost_ratio = T * dt / reference_hours
    uids = [u["uid"] for u in bio_units]

    unit_hours = [(uid, t) for uid in uids for t in range(T)]
    boundaries = [(uid, t) for uid in uids for t in range(T + 1)]
    # i 为机组，t = 0, …, T-1 为时段，k = 0, …, T 为时段边界。
    # P[i,t] ≥ 0 为机组有功出力，单位为万千瓦。
    P = model.add_var("P_bio", index_set=unit_hours)
    # u[i,t] ∈ {0,1} 为开机状态，1 表示运行。
    u = model.add_var("u_bio", index_set=unit_hours, ub=1.0, vtype="B")
    # u_init[i] ∈ {0,1} 为仿真前一时段的开机状态，由求解器确定。
    # 索引挂在第 0 时段，与首时段一起纳入滚动求解。
    u_init = model.add_var("u_bio_init", index_set=[(uid, 0) for uid in uids], ub=1.0, vtype="B")
    # v[i,t], w[i,t] ∈ [0,1] 分别表示启动、停机，对应 MATLAB 的 v_bio / w_bio。
    # 当 u 为整数时，v[i,t] = max(0, u[i,t] - u[i,t-1])，w[i,t] = max(0, u[i,t-1] - u[i,t])。
    y_st = model.add_var("y_st_bio", index_set=unit_hours, ub=1.0)
    y_sd = model.add_var("y_sd_bio", index_set=unit_hours, ub=1.0)
    # V[i,k], W[i,k] ≥ 0 为截至边界 k 的累计启动、停机次数，统计前 k 个时段。
    start_count = model.add_var("V_bio_count", index_set=boundaries)
    stop_count = model.add_var("W_bio_count", index_set=boundaries)

    # 生物质计入系统最小化目标的成本 C_bio = C_gen + C_start + C_stop + C_FOM，单位为万元。
    total_cost = 0.0

    for unit in bio_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        maintenance_t = unit["timeseries"]["maintenance_t"]

        min_up_h = int(st["min_up_h"])
        min_down_h = int(st["min_down_h"])
        is_heating_unit = st.get("is_heating_unit", False)
        # 最大技术出力 P_max[i] = P_nom[i] × (1 - d[i])，d[i] 为两期共用的受阻率。
        p_max = p_nom * (1 - st["p_max_derate_ratio_nonheating"])
        fuel_cost_unit = st["fuel_cost_wan_yuan_per_wan_kwh"]
        startup_cost = st["startup_cost_wan_yuan"]
        shutdown_cost = st["shutdown_cost_wan_yuan"]

        energy_limit = st.get("period_energy_limit_wan_kwh")
        if energy_limit is None:
            energy_limit = st["annual_energy_max_yi_kwh"] * 10000.0
        # 固定运维成本 C_FOM = Σ_i (c_FOM[i] × P_nom[i] × α)。
        total_cost += st["fom_wan_yuan_per_wan_kw_year"] * p_nom * fixed_cost_ratio
        period_energy = 0.0
        # 最小开停机时间从仿真期内的启停事件起算，累计次数初值 V[i,0] = W[i,0] = 0。
        model.add_constr(start_count[uid, 0] == 0, name=f"bio_start_count_initial_{uid}")
        model.add_constr(stop_count[uid, 0] == 0, name=f"bio_stop_count_initial_{uid}")

        for t in range(T):
            online = u[uid, t]
            u_prev = u[uid, t - 1] if t > 0 else u_init[uid, 0]
            start = y_st[uid, t]
            stop = y_sd[uid, t]
            # 状态转移 u[i,t] - u_prev = v[i,t] - w[i,t]，其中 t = 0 时 u_prev = u_init[i]。
            # 同一时段启停互斥，即 v[i,t] + w[i,t] ≤ 1。
            model.add_constr(online - u_prev == start - stop, name=f"bio_logic_{uid}_{t}")
            model.add_constr(start + stop <= 1, name=f"bio_mutex_{uid}_{t}")
            # 启动上界 v[i,t] ≤ min(u[i,t], 1 - u_prev)。
            # 停机上界 w[i,t] ≤ min(u_prev, 1 - u[i,t])，状态不变时两个事件均为 0。
            model.add_constr(start <= online, name=f"bio_start_online_{uid}_{t}")
            model.add_constr(start <= 1 - u_prev, name=f"bio_start_prev_offline_{uid}_{t}")
            model.add_constr(stop <= u_prev, name=f"bio_stop_prev_online_{uid}_{t}")
            model.add_constr(stop <= 1 - online, name=f"bio_stop_offline_{uid}_{t}")

            # 检修停机 u[i,t] ≤ 1 - m[i,t]，检修标记 m[i,t] = 1 时强制停机。
            model.add_constr(online <= 1 - maintenance_t[t], name=f"bio_maint_{uid}_{t}")
            # 供暖必开 u[i,t] ≥ a[i] × h[t]，a[i] 为供暖机组标记，h[t] 为供暖期标记。
            if is_heating_unit and is_heating_t[t]:
                model.add_constr(online >= 1, name=f"bio_heating_on_{uid}_{t}")

            # 最小出力 P_min[i,t] = P_nom[i] × (h[t] × r_heat[i] + (1 - h[t]) × r_nonheat[i])。
            # 出力边界 P_min[i,t] × u[i,t] ≤ P[i,t] ≤ P_max[i] × u[i,t]。
            h = is_heating_t[t]
            p_min_ratio = h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]
            model.add_constr(P[uid, t] >= p_nom * p_min_ratio * online, name=f"bio_pmin_{uid}_{t}")
            model.add_constr(P[uid, t] <= p_max * online, name=f"bio_pmax_{uid}_{t}")

            # 累计次数递推 V[i,t+1] - V[i,t] = v[i,t]，W[i,t+1] - W[i,t] = w[i,t]。
            start_total = start_count[uid, t + 1]
            stop_total = stop_count[uid, t + 1]
            model.add_constr(start_total - start_count[uid, t] == start, name=f"bio_start_count_{uid}_{t}")
            model.add_constr(stop_total - stop_count[uid, t] == stop, name=f"bio_stop_count_{uid}_{t}")
            # 最近 T_up 个时段内的启动次数 V[i,t+1] - V[i,max(0,t-T_up+1)] ≤ u[i,t]。
            # 最近 T_down 个时段内的停机次数 W[i,t+1] - W[i,max(0,t-T_down+1)] ≤ 1 - u[i,t]。
            up_start = max(0, t - min_up_h + 1)
            down_start = max(0, t - min_down_h + 1)
            model.add_constr(start_total - start_count[uid, up_start] <= online, name=f"bio_min_up_{uid}_{t}")
            model.add_constr(stop_total - stop_count[uid, down_start] <= 1 - online, name=f"bio_min_down_{uid}_{t}")

            # 发电成本 C_gen = Σ_i Σ_t (c_gen[i] × P[i,t] × Δt)。
            # 启停成本 C_start = Σ_i Σ_t (c_start[i] × v[i,t])，C_stop = Σ_i Σ_t (c_stop[i] × w[i,t])。
            energy = P[uid, t] * dt
            total_cost += fuel_cost_unit * energy + startup_cost * start + shutdown_cost * stop
            period_energy += energy

        # 本期发电量预算 Σ_t (P[i,t] × Δt) ≤ E_limit[i]，单位为万千瓦时。
        model.add_constr(period_energy <= energy_limit, name=f"bio_annual_energy_{uid}")

    return total_cost
