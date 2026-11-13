# src/psopt/models/storage.py
"""
独立储能运行模型构建模块。

电化学储能、抽水蓄能、氢储能和压缩空气储能对应 MATLAB 算例。

uid 唯一标识省份 p、分区 r 下的设备 i，t 为调度时段。
功率为万千瓦，电量为万千瓦时，储氢质量为 kg，成本为万元。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_storage(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建四类独立储能的变量、约束及成本表达式。"""
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    total_cost = Expr(0.0)

    # ==================== 0. 分区储能方向一致（开关 system.static.storage_direction_consistency，缺省 true）====================
    # 同一分区内电化学、氢、压缩空气、抽蓄只能同充或同放，允许部分设备不充不放，不得一部分充电、另一部分放电。
    # 分区方向变量 U_ch、U_dis 互斥；设备充电状态 ≤ U_ch，放电状态 ≤ U_dis。
    # 电化学储能无独立放电状态（非充电即允许放电），以放电功率上界 P_d ≤ P_rated·U_dis 约束。
    # 分区仅一台储能时，单机互斥已保证方向一致，不建立冗余变量与约束。
    zone_id_sto = zone_data["zone_id"]
    n_storage = sum(len(zone_data.get(k, {}).get("units", [])) for k in ("battery", "pumped_hydro", "hydrogen", "caes"))
    unified = bool(sys_data["system"].get("static", {}).get("storage_direction_consistency", True)) and n_storage >= 2
    if unified:
        sto_zone_intervals = [(zone_id_sto, t) for t in range(T)]
        U_ch = model.add_var("u_sto_zone_ch", index_set=sto_zone_intervals, ub=1.0, vtype="B")
        U_dis = model.add_var("u_sto_zone_dis", index_set=sto_zone_intervals, ub=1.0, vtype="B")
        for t in range(T):
            model.add_constr(U_ch[zone_id_sto, t] + U_dis[zone_id_sto, t] <= 1, name=f"sto_zone_mutex_{zone_id_sto}_{t}")

    # ==================== 1. MATLAB 电化学储能运行模型 ====================
    bat_units = zone_data.get("battery", {}).get("units", [])
    if bat_units:
        uids = [u["uid"] for u in bat_units]
        intervals = [(uid, t) for uid in uids for t in range(T)]

        # P_c、P_d、R_hot 分别为充电功率、放电功率和向上热备用，单位均为万千瓦。
        P_c = model.add_var("P_bat_c", index_set=intervals)
        P_d = model.add_var("P_bat_d", index_set=intervals)
        R_hot = model.add_var("R_bat_hot", index_set=intervals)

        # u_c 为唯一的二元状态，1 允许充电，0 允许放电。功率为零时可以待机。
        u_c = model.add_var("u_bat_c", index_set=intervals, ub=1.0, vtype="B")

        # E[k] 为边界 k 的储能量（万千瓦时），时段 t 从 E[t] 转移至 E[t+1]。
        # E[0] 与其余边界一同优化，初始 SOC = E[0] / E_rated。
        boundaries = [(uid, k) for uid in uids for k in range(T + 1)]
        E = model.add_var("E_bat", index_set=boundaries, lb=-float("inf"))

        # 固定运维按模拟时长折算。旧 JSON 缺省时按全年 8760 小时为基准。
        reference_hours = sys_data["system"].get("static", {}).get("fixed_cost_reference_hours", 8760)
        period_ratio = T * dt / reference_hours

        for unit in bat_units:
            uid = unit["uid"]
            p_nom = unit["power_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]

            eta_c = st["eta_charge"]
            eta_d = st["eta_discharge"]
            self_dis = st["self_discharge_per_h"]
            e_min = e_nom * st["soc_min"]
            e_max = e_nom * st["soc_max"]
            can_provide_reserve = st.get("can_provide_hot_reserve", True)
            reserve_duration = st["reserve_duration_h"] if can_provide_reserve else 0.0

            # MATLAB §4.5 仅计固定运维 C_fom = (c_P·P_rated + c_E·E_rated)·T·Δt/H_ref。
            # JSON 的两项运维单价分别由对应的单位投资乘年度运维费率得到，成本单位为万元。
            om_ratio = st["om_ratio_per_year"]
            om_power = st["capex_power_wan_yuan_per_wan_kw"] * om_ratio
            om_energy = st["capex_energy_wan_yuan_per_wan_kwh"] * om_ratio
            total_cost += (om_power * p_nom + om_energy * e_nom) * period_ratio

            # 所有边界均满足 SOC_min·E_rated ≤ E[k] ≤ SOC_max·E_rated。
            for k in range(T + 1):
                model.add_constr(E[uid, k] >= e_min, name=f"bat_soc_min_{uid}_{k}")
                model.add_constr(E[uid, k] <= e_max, name=f"bat_soc_max_{uid}_{k}")

            # 仿真周期末的储能量恢复至期初，E[T] = E[0]。
            model.add_constr(E[uid, T] == E[uid, 0], name=f"bat_soc_final_{uid}")

            for t in range(T):
                # 充放电上限 0 ≤ P_c ≤ P_rated·u_c，0 ≤ P_d ≤ P_rated·(1-u_c)，由同一状态保证互斥。
                discharge_limit = p_nom * (1 - u_c[uid, t])
                model.add_constr(P_c[uid, t] <= p_nom * u_c[uid, t], name=f"bat_ch_max_{uid}_{t}")
                model.add_constr(P_d[uid, t] <= discharge_limit, name=f"bat_dis_max_{uid}_{t}")
                if unified:
                    model.add_constr(u_c[uid, t] <= U_ch[zone_id_sto, t], name=f"bat_zone_ch_{uid}_{t}")
                    model.add_constr(P_d[uid, t] <= p_nom * U_dis[zone_id_sto, t], name=f"bat_zone_dis_{uid}_{t}")

                # 小时级库存递推，E[t+1] = (1-σ)·E[t] + (η_c·P_c - P_d/η_d)·Δt。
                model.add_constr(
                    E[uid, t + 1] == (1 - self_dis) * E[uid, t]
                    + (eta_c * P_c[uid, t] - P_d[uid, t] / eta_d) * dt,
                    name=f"bat_soc_bal_{uid}_{t}",
                )

                if can_provide_reserve:
                    # 放电与热备用共用非充电状态下的功率余量，P_d + R_hot ≤ P_rated·(1-u_c)。
                    model.add_constr(P_d[uid, t] + R_hot[uid, t] <= discharge_limit,
                                     name=f"bat_hot_power_{uid}_{t}")
                    # 时段末库存须支持持续 τ 小时的备用，R_hot·τ ≤ η_d·(E[t+1] - E_min)。
                    model.add_constr(R_hot[uid, t] * reserve_duration <= eta_d * (E[uid, t + 1] - e_min),
                                     name=f"bat_hot_energy_{uid}_{t}")
                else:
                    # 显式关闭设备备用时，保留供系统层汇总的 R_hot 变量并将其固定为零。
                    model.add_constr(R_hot[uid, t] == 0, name=f"bat_hot_disabled_{uid}_{t}")

    # ==================== 2. MATLAB 抽水蓄能运行模型 ====================
    ps_units = zone_data.get("pumped_hydro", {}).get("units", [])
    if ps_units:
        uids = [u["uid"] for u in ps_units]
        zone_id = zone_data["zone_id"]
        intervals = [(uid, t) for uid in uids for t in range(T)]

        # P_g ≥ 0 为发电功率，P_p ≥ 0 为抽水耗电功率，R_hot ≥ 0 为向上热备用，单位为万千瓦。
        P_g = model.add_var("P_ps_g", index_set=intervals)
        P_p = model.add_var("P_ps_p", index_set=intervals)
        R_hot = model.add_var("R_ps_hot", index_set=intervals)
        # u_g、u_p ∈ {0, 1} 分别表示发电、抽水状态，均为 0 时待机。
        u_g = model.add_var("u_ps_g", index_set=intervals, ub=1.0, vtype="B")
        u_p = model.add_var("u_ps_p", index_set=intervals, ub=1.0, vtype="B")
        # E_initial 为期初库存，E[uid, t] 为时段 t 结束时的库存，单位为万千瓦时。
        # 两者合起来对应 MATLAB 的 T+1 个库存边界，期初库存参与优化。
        E_initial = model.add_var("E_ps_initial", index_set=uids)
        E = model.add_var("E_ps", index_set=intervals)

        multiple_units = len(ps_units) > 1 and not unified   # 开关开启时由分区统一方向变量替代抽蓄原分区方向
        if multiple_units:
            # 多机分区用两个二元变量表示发电和抽水方向。单机分区由机组互斥约束保证方向一致。
            zone_intervals = [(zone_id, t) for t in range(T)]
            u_zone_g = model.add_var("u_ps_zone_g", index_set=zone_intervals, ub=1.0, vtype="B")
            u_zone_p = model.add_var("u_ps_zone_p", index_set=zone_intervals, ub=1.0, vtype="B")
            # 同一分区同一时段最多允许一个方向，u_zone_g + u_zone_p ≤ 1。
            for key in zone_intervals:
                model.add_constr(u_zone_g[key] + u_zone_p[key] <= 1, name=f"ps_zone_mutex_{zone_id}_{key[1]}")

        reference_hours = sys_data["system"]["static"]["fixed_cost_reference_hours"]
        period_ratio = T * dt / reference_hours
        for unit in ps_units:
            uid = unit["uid"]
            p_nom = unit["p_nom_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]
            maintenance_t = unit["timeseries"]["maintenance_t"]

            pump_min = st["pump_p_min_wan_kw"]
            pump_max = st["pump_p_max_wan_kw"]
            reserve_duration = st["reserve_duration_h"]
            eta_g = st["eta_gen"]
            eta_p = st["eta_pump"]
            e_min = e_nom * st["soc_min"]
            e_max = e_nom * st["soc_max"]

            # 期初库存满足 E_min ≤ E_initial ≤ E_max，末时段库存恢复至期初，E[T-1] = E_initial。
            initial = E_initial[(uid,)]
            model.add_constr(initial >= e_min, name=f"ps_initial_min_{uid}")
            model.add_constr(initial <= e_max, name=f"ps_initial_max_{uid}")
            model.add_constr(E[uid, T - 1] == initial, name=f"ps_soc_final_{uid}_{T - 1}")

            # MATLAB 抽蓄运行成本仅计固定运维，单机费用为 c_FOM × P_nom × T × Δt / H_ref，单位为万元。
            total_cost += st["fom_wan_yuan_per_wan_kw_year"] * p_nom * period_ratio

            for t in range(T):
                key = uid, t
                available = 1 - maintenance_t[t]

                # 定速和变速共用 P_p,min·u_p ≤ P_p ≤ P_p,max·u_p。定速机组的上下限相等。
                model.add_constr(P_p[key] >= pump_min * u_p[key], name=f"ps_pump_min_{uid}_{t}")
                model.add_constr(P_p[key] <= pump_max * u_p[key], name=f"ps_pump_max_{uid}_{t}")
                # 单机抽发互斥 u_g + u_p ≤ 1，检修时 u_g、u_p ≤ 1 - m。
                model.add_constr(u_g[key] + u_p[key] <= 1, name=f"ps_mutex_{uid}_{t}")
                model.add_constr(u_g[key] <= available, name=f"ps_gen_maint_{uid}_{t}")
                model.add_constr(u_p[key] <= available, name=f"ps_pump_maint_{uid}_{t}")
                if unified:
                    model.add_constr(u_g[key] <= U_dis[zone_id_sto, t], name=f"ps_sto_zone_gen_{uid}_{t}")
                    model.add_constr(u_p[key] <= U_ch[zone_id_sto, t], name=f"ps_sto_zone_pump_{uid}_{t}")
                if multiple_units:
                    # 单机状态服从分区方向，u_g ≤ u_zone_g，u_p ≤ u_zone_p。
                    model.add_constr(u_g[key] <= u_zone_g[zone_id, t], name=f"ps_zone_gen_{uid}_{t}")
                    model.add_constr(u_p[key] <= u_zone_p[zone_id, t], name=f"ps_zone_pump_{uid}_{t}")

                # 发电和热备用共用发电工况容量，P_g + R_hot ≤ P_nom·u_g。待机、抽水或检修时备用为零。
                model.add_constr(P_g[key] + R_hot[key] <= p_nom * u_g[key], name=f"ps_hot_power_{uid}_{t}")
                # 时段末库存须支持所属省规定的备用时长 τ，R_hot·τ ≤ η_g·(E_t - E_min)。
                model.add_constr(R_hot[key] * reserve_duration <= eta_g * (E[key] - e_min),
                                 name=f"ps_hot_energy_{uid}_{t}")

                # 库存递推 E_t = E_prev + (η_p·P_p - P_g/η_g)·Δt，首时段的 E_prev 为期初库存。
                previous = E[uid, t - 1] if t > 0 else initial
                model.add_constr(E[key] == previous + (eta_p * P_p[key] - P_g[key] / eta_g) * dt,
                                 name=f"ps_soc_bal_{uid}_{t}")
                # 时段末库存满足 SOC_min·E_nom ≤ E_t ≤ SOC_max·E_nom。
                model.add_constr(E[key] >= e_min, name=f"ps_soc_min_{uid}_{t}")
                model.add_constr(E[key] <= e_max, name=f"ps_soc_max_{uid}_{t}")

    # ==================== 3. MATLAB 氢储能运行模型 §1.23、§2.15、§3、§4 ====================
    h2_units = zone_data.get("hydrogen", {}).get("units", [])
    if h2_units:
        uids = [unit["uid"] for unit in h2_units]
        intervals = [(uid, t) for uid in uids for t in range(T)]
        # P_h2_charge、P_h2_discharge 分别是制氢耗电和燃料电池发电功率，单位为万千瓦。
        P_el = model.add_var("P_h2_el", index_set=intervals)
        P_fc = model.add_var("P_h2_fc", index_set=intervals)
        # u_h2_ch、u_h2_dis 分别表示制氢和发电状态，均为 0 时待命。
        u_el = model.add_var("u_h2_el", index_set=intervals, ub=1.0, vtype="B")
        u_fc = model.add_var("u_h2_fc", index_set=intervals, ub=1.0, vtype="B")
        # R_h2_hot ≥ 0 为燃料电池预留的热备用功率，单位为万千瓦。
        R_hot = model.add_var("R_h2_hot", index_set=intervals)
        # MATLAB H_h2 有 T+1 个边界，H2_initial 对应首列，H2_tank[t] 对应时段 t 末。
        H2_initial = model.add_var("H2_initial", index_set=uids)
        H2 = model.add_var("H2_tank", index_set=intervals)

        reference_hours = sys_data["system"]["static"]["fixed_cost_reference_hours"]
        fixed_cost_ratio = T * dt / reference_hours

        for unit in h2_units:
            uid = unit["uid"]
            st = unit["static"]
            p_el_nom = st["electrolyzer_power_wan_kw"]
            p_fc_nom = st["fuelcell_power_wan_kw"]
            p_el_min = p_el_nom * st["electrolyzer_p_min_ratio"]
            p_fc_min = p_fc_nom * st["fuelcell_p_min_ratio"]
            tank_cap = st["tank_capacity_kg"]
            h2_min = tank_cap * st["tank_sot_min"]
            h2_max = tank_cap * st["tank_sot_max"]
            el_kg_per_wan_kwh = st["electrolyzer_efficiency_kg_per_wan_kwh"]
            fc_wan_kwh_per_kg = st["fuelcell_efficiency_kwh_per_kg"] / 10000
            retention = 1 - st["tank_self_discharge_per_h"]
            reserve_duration = st["reserve_duration_h"]
            available_t = unit["timeseries"]["available_t"]

            # H_min ≤ H_0 ≤ H_max，初始库存由求解器决定，H_T = H_0 闭合仿真周期。
            initial = H2_initial[(uid,)]
            model.add_constr(initial >= h2_min, name=f"h2_initial_min_{uid}")
            model.add_constr(initial <= h2_max, name=f"h2_initial_max_{uid}")
            model.add_constr(H2[uid, T - 1] == initial, name=f"h2_bal_final_{uid}")

            # MATLAB C_h2 = C_h2_FOM，C_h2_variable = 0。
            # 固定运维 = (EL_FOM×EL_POWER + TANK_FOM×TANK_KG + FC_FOM×FC_POWER)×T×Δt/H_ref。
            # JSON 运维单价已按万元归一，模型内仅做周期折算。
            h2_fom = (
                st["fom_electrolyzer_wan_yuan_per_wan_kw_year"] * p_el_nom
                + st["fom_tank_wan_yuan_per_kg_year"] * tank_cap
                + st["fom_fuelcell_wan_yuan_per_wan_kw_year"] * p_fc_nom
            )
            total_cost += h2_fom * fixed_cost_ratio

            for t in range(T):
                key = uid, t
                # 各侧满足 P_min×u ≤ P ≤ P_rated×u，功率非负由变量下界实现。
                model.add_constr(P_el[key] >= p_el_min * u_el[key], name=f"h2_el_min_{uid}_{t}")
                model.add_constr(P_el[key] <= p_el_nom * u_el[key], name=f"h2_el_max_{uid}_{t}")
                model.add_constr(P_fc[key] >= p_fc_min * u_fc[key], name=f"h2_fc_min_{uid}_{t}")
                model.add_constr(P_fc[key] <= p_fc_nom * u_fc[key], name=f"h2_fc_max_{uid}_{t}")

                # MATLAB u_h2_ch ≤ Available，u_h2_ch + u_h2_dis ≤ Available。
                # Available 为 0 时双侧停机，为 1 时至多运行一侧。
                model.add_constr(u_el[key] <= available_t[t], name=f"h2_el_available_{uid}_{t}")
                model.add_constr(u_el[key] + u_fc[key] <= available_t[t], name=f"h2_mutex_{uid}_{t}")
                if unified:
                    model.add_constr(u_el[key] <= U_ch[zone_id_sto, t], name=f"h2_zone_ch_{uid}_{t}")
                    model.add_constr(u_fc[key] <= U_dis[zone_id_sto, t], name=f"h2_zone_dis_{uid}_{t}")

                # H_{t+1} = (1 − 损失率)×H_t + 产氢系数×P_el×Δt − P_fc×Δt/发电系数。
                # 发电系数已从千瓦时/kg 换算为万千瓦时/kg，库存与产耗氢均为 kg。
                previous = H2[uid, t - 1] if t else initial
                produced = P_el[key] * el_kg_per_wan_kwh * dt
                consumed = P_fc[key] * dt / fc_wan_kwh_per_kg
                model.add_constr(H2[key] == retention * previous + produced - consumed, name=f"h2_bal_{uid}_{t}")
                model.add_constr(H2[key] >= h2_min, name=f"h2_sot_min_{uid}_{t}")
                model.add_constr(H2[key] <= h2_max, name=f"h2_sot_max_{uid}_{t}")

                # P_fc + R_h2_hot ≤ FC_POWER×u_h2_dis，在线发电与备用共用额定功率。
                model.add_constr(P_fc[key] + R_hot[key] <= p_fc_nom * u_fc[key], name=f"h2_hot_power_{uid}_{t}")
                # R_h2_hot×备用时长 ≤ (H_{t+1} − H_min)×发电系数，双方单位均为万千瓦时。
                # 备用是预留能力，质量平衡只扣除实际发电耗氢。
                model.add_constr(
                    R_hot[key] * reserve_duration <= (H2[key] - h2_min) * fc_wan_kwh_per_kg,
                    name=f"h2_hot_inventory_{uid}_{t}",
                )

    # ==================== 4. MATLAB 压缩空气储能运行模型 ====================
    caes_units = zone_data.get("caes", {}).get("units", [])
    if caes_units:
        uids = [u["uid"] for u in caes_units]
        intervals = [(uid, t) for uid in uids for t in range(T)]
        # 分别对应 MATLAB 的压缩耗电、膨胀发电和向上热备用，单位均为万千瓦。
        P_c = model.add_var("P_caes_c", index_set=intervals)
        P_d = model.add_var("P_caes_d", index_set=intervals)
        R_hot = model.add_var("R_caes_hot", index_set=intervals)
        u_c = model.add_var("u_caes_c", index_set=intervals, ub=1.0, vtype="B")
        u_d = model.add_var("u_caes_d", index_set=intervals, ub=1.0, vtype="B")
        # E_initial 对应 MATLAB 库存首列，E[t] 对应时段 t 末的库存。
        E_initial = model.add_var("E_caes_initial", index_set=uids)
        E = model.add_var("E_caes", index_set=intervals)

        reference_hours = sys_data["system"]["static"]["fixed_cost_reference_hours"]
        fixed_cost_ratio = T * dt / reference_hours

        for unit in caes_units:
            uid = unit["uid"]
            p_nom = unit["power_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]
            p_dis_min = p_nom * st["discharge_p_min_ratio"]
            eta_c = st["eta_charge"]
            eta_d = st["eta_discharge"]
            retention = 1 - st["self_discharge_per_h"]
            reserve_duration = st["reserve_duration_h"]
            e_min = e_nom * st["soc_min"]
            e_max = e_nom * st["soc_max"]

            # 初始库存由求解器在上下限内确定，期末库存恢复到期初。
            initial = E_initial[(uid,)]
            model.add_constr(initial >= e_min, name=f"caes_initial_min_{uid}")
            model.add_constr(initial <= e_max, name=f"caes_initial_max_{uid}")
            model.add_constr(E[uid, T - 1] == initial, name=f"caes_soc_final_{uid}")

            # 固定运维单价已按万元输入，按仿真时长折算。JSON 的普通充放电运维费保留但不计入目标。
            fixed_cost = (
                st["om_power_wan_yuan_per_wan_kw_year"] * p_nom
                + st["om_energy_wan_yuan_per_wan_kwh_year"] * e_nom
            )
            total_cost += fixed_cost * fixed_cost_ratio
            # 补燃气耗与气价成对提供，乘积为单位放电补燃成本（万元/万千瓦时）。
            fuel_cost = 0.0
            if "fuel_consumption_per_wan_kwh" in st or "fuel_price_wan_yuan_per_unit" in st:
                fuel_cost = st["fuel_consumption_per_wan_kwh"] * st["fuel_price_wan_yuan_per_unit"]

            for t in range(T):
                key = uid, t
                # 压缩与膨胀互斥，两状态都为 0 时待机，膨胀发电时须达到最小出力。
                model.add_constr(P_c[key] <= p_nom * u_c[key], name=f"caes_ch_max_{uid}_{t}")
                model.add_constr(P_d[key] >= p_dis_min * u_d[key], name=f"caes_dis_min_{uid}_{t}")
                model.add_constr(u_c[key] + u_d[key] <= 1, name=f"caes_mutex_{uid}_{t}")
                if unified:
                    model.add_constr(u_c[key] <= U_ch[zone_id_sto, t], name=f"caes_zone_ch_{uid}_{t}")
                    model.add_constr(u_d[key] <= U_dis[zone_id_sto, t], name=f"caes_zone_dis_{uid}_{t}")

                # 首小时从期初库存递推，同样扣除该小时的自损耗。
                previous = E[uid, t - 1] if t else initial
                model.add_constr(
                    E[key] == retention * previous + (eta_c * P_c[key] - P_d[key] / eta_d) * dt,
                    name=f"caes_soc_bal_{uid}_{t}",
                )
                model.add_constr(E[key] >= e_min, name=f"caes_soc_min_{uid}_{t}")
                model.add_constr(E[key] <= e_max, name=f"caes_soc_max_{uid}_{t}")

                # 仅发电状态可提供热备用，实际发电与备用共享膨胀机额定功率。
                model.add_constr(P_d[key] + R_hot[key] <= p_nom * u_d[key], name=f"caes_hot_power_{uid}_{t}")
                # 以时段末可用库存校核备用时长，备用预留不重复扣减库存。
                model.add_constr(
                    reserve_duration * R_hot[key] <= eta_d * (E[key] - e_min),
                    name=f"caes_hot_energy_{uid}_{t}",
                )
                if fuel_cost:
                    total_cost += fuel_cost * P_d[key] * dt

    # 汇总四类独立储能各自的运行成本，供系统总目标函数使用。
    return total_cost
