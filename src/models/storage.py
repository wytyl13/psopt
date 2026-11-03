# src/psopt/models/storage.py
"""
独立储能运行模型构建模块。
对应 PDF 2.2 节。
包含：电池、抽水蓄能、氢储能、压缩空气储能的能量平衡、充放电约束、备用约束及成本。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_storage(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    total_cost = 0.0

    # ==================== 1. 电池储能 ====================
    bat_units = zone_data.get("battery", {}).get("units", [])
    if bat_units:
        uids = [u["uid"] for u in bat_units]
        P_c = model.add_var("P_bat_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        P_d = model.add_var("P_bat_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        E = model.add_var("E_bat", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        u_c = model.add_var("u_bat_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
        u_d = model.add_var("u_bat_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
        
        for unit in bat_units:
            uid = unit["uid"]
            p_nom = unit["power_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]
            
            eta_c = st["eta_charge"]
            eta_d = st["eta_discharge"]
            self_dis = st["self_discharge_per_h"]
            
            # 固定运维
            total_cost = total_cost + st.get("om_power_wan_yuan_per_wan_kw_year", 0.0) * p_nom
            
            for t in range(T):
                # 功率限制与互斥
                model.add_constr(P_c[uid, t] <= p_nom * u_c[uid, t], name=f"bat_ch_max_{uid}_{t}")
                model.add_constr(P_d[uid, t] <= p_nom * u_d[uid, t], name=f"bat_dis_max_{uid}_{t}")
                model.add_constr(u_c[uid, t] + u_d[uid, t] <= 1, name=f"bat_mutex_{uid}_{t}")
                
                # SOC 平衡
                if t == 0:
                    model.add_constr(E[uid, t] == P_c[uid, t] * eta_c - P_d[uid, t] / eta_d, name=f"bat_soc_init_{uid}_{t}")
                else:
                    model.add_constr(
                        E[uid, t] == E[uid, t-1] * (1 - self_dis) + P_c[uid, t] * eta_c - P_d[uid, t] / eta_d,
                        name=f"bat_soc_bal_{uid}_{t}"
                    )
                # 期末闭环（回到下限水平，与 soc_min 相容；期末=0 会与下限矛盾导致不可行）
                if t == T - 1:
                    model.add_constr(E[uid, t] == e_nom * st["soc_min"], name=f"bat_soc_final_{uid}_{t}")

                # 容量限制
                model.add_constr(E[uid, t] >= e_nom * st["soc_min"], name=f"bat_soc_min_{uid}_{t}")
                model.add_constr(E[uid, t] <= e_nom * st["soc_max"], name=f"bat_soc_max_{uid}_{t}")
                
                # 寿命损耗 (简单线性折旧)
                # 成本 = (充放电量/2) / 总循环寿命 * 总投资
                capex_total = p_nom * st.get("capex_power_wan_yuan_per_wan_kw", 0.0) + e_nom * st.get("capex_energy_wan_yuan_per_wan_kwh", 0.0)
                cycle_life = st.get("cycle_life", 6000)
                deg_cost = (P_c[uid, t] + P_d[uid, t]) * 0.5 * dt / (e_nom * cycle_life) * capex_total * st.get("replacement_factor", 1.0)
                total_cost = total_cost + deg_cost

    # ==================== 2. 抽水蓄能 ====================
    ps_units = zone_data.get("pumped_hydro", {}).get("units", [])
    if ps_units:
        uids = [u["uid"] for u in ps_units]
        P_g = model.add_var("P_ps_g", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        P_p = model.add_var("P_ps_p", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        E = model.add_var("E_ps", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        u_g = model.add_var("u_ps_g", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
        u_p = model.add_var("u_ps_p", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
        
        for unit in ps_units:
            uid = unit["uid"]
            p_nom = unit["p_nom_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]
            
            eta_g = st["eta_gen"]
            eta_p = st["eta_pump"]
            pump_p_min = st.get("pump_p_min_ratio", 0.0) * p_nom
            
            # 固定运维
            total_cost = total_cost + st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
            
            for t in range(T):
                # 发电/抽水功率限制及互斥
                model.add_constr(P_g[uid, t] <= p_nom * u_g[uid, t], name=f"ps_gen_max_{uid}_{t}")
                if st.get("pump_mode") == "fixed_speed":
                    # 定速抽水，功率恒定等于额定
                    model.add_constr(P_p[uid, t] == p_nom * u_p[uid, t], name=f"ps_pump_fixed_{uid}_{t}")
                else:
                    model.add_constr(P_p[uid, t] >= pump_p_min * u_p[uid, t], name=f"ps_pump_min_{uid}_{t}")
                    model.add_constr(P_p[uid, t] <= p_nom * u_p[uid, t], name=f"ps_pump_max_{uid}_{t}")
                
                model.add_constr(u_g[uid, t] + u_p[uid, t] <= 1, name=f"ps_mutex_{uid}_{t}")
                
                # SOC 平衡
                if t == 0:
                    model.add_constr(E[uid, t] == P_p[uid, t] * eta_p - P_g[uid, t] / eta_g, name=f"ps_soc_init_{uid}_{t}")
                else:
                    model.add_constr(E[uid, t] == E[uid, t-1] + P_p[uid, t] * eta_p - P_g[uid, t] / eta_g, name=f"ps_soc_bal_{uid}_{t}")
                if t == T - 1:
                    model.add_constr(E[uid, t] == e_nom * st["soc_min"], name=f"ps_soc_final_{uid}_{t}")
                    
                # 容量限制
                model.add_constr(E[uid, t] >= e_nom * st["soc_min"], name=f"ps_soc_min_{uid}_{t}")
                model.add_constr(E[uid, t] <= e_nom * st["soc_max"], name=f"ps_soc_max_{uid}_{t}")

    # ==================== 3. 氢储能 ====================
    h2_units = zone_data.get("hydrogen", {}).get("units", [])
    if h2_units:
        uids = [u["uid"] for u in h2_units]
        P_el = model.add_var("P_h2_el", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 电解耗电
        P_fc = model.add_var("P_h2_fc", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 燃料电池发电
        H2 = model.add_var("H2_tank", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 储氢量
        u_el = model.add_var("u_h2_el", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
        u_fc = model.add_var("u_h2_fc", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

        for unit in h2_units:
            uid = unit["uid"]
            st = unit["static"]
            p_el_nom = st["electrolyzer_power_wan_kw"]
            p_fc_nom = st["fuelcell_power_wan_kw"]
            tank_cap = st["tank_capacity_kg"]
            
            eta_el = st["electrolyzer_efficiency_kg_per_wan_kwh"]
            eta_fc = st["fuelcell_efficiency_kwh_per_kg"]
            
            total_cost = total_cost + st["fom_electrolyzer_wan_yuan_per_wan_kw_year"] * p_el_nom + st["fom_fuelcell_wan_yuan_per_wan_kw_year"] * p_fc_nom

            for t in range(T):
                # 电解槽限制
                model.add_constr(P_el[uid, t] >= p_el_nom * st["electrolyzer_p_min_ratio"] * u_el[uid, t], name=f"h2_el_min_{uid}_{t}")
                model.add_constr(P_el[uid, t] <= p_el_nom * u_el[uid, t], name=f"h2_el_max_{uid}_{t}")
                
                # 燃料电池限制
                model.add_constr(P_fc[uid, t] <= p_fc_nom * u_fc[uid, t], name=f"h2_fc_max_{uid}_{t}")
                
                # 互斥
                model.add_constr(u_el[uid, t] + u_fc[uid, t] <= 1, name=f"h2_mutex_{uid}_{t}")
                
                # 储氢平衡 (充: P_el*eta_el, 放: P_fc/eta_fc)
                if t == 0:
                    model.add_constr(H2[uid, t] == P_el[uid, t] * eta_el - P_fc[uid, t] / eta_fc, name=f"h2_bal_init_{uid}_{t}")
                else:
                    model.add_constr(H2[uid, t] == H2[uid, t-1] * (1 - st["tank_self_discharge_per_h"]) + P_el[uid, t] * eta_el - P_fc[uid, t] / eta_fc, name=f"h2_bal_{uid}_{t}")
                if t == T - 1:
                    model.add_constr(H2[uid, t] == tank_cap * st["tank_sot_min"], name=f"h2_bal_final_{uid}_{t}")
                
                # 容量限制
                model.add_constr(H2[uid, t] >= tank_cap * st["tank_sot_min"], name=f"h2_sot_min_{uid}_{t}")
                model.add_constr(H2[uid, t] <= tank_cap * st["tank_sot_max"], name=f"h2_sot_max_{uid}_{t}")

    # ==================== 4. 压缩空气储能 (CAES) ====================
    caes_units = zone_data.get("caes", {}).get("units", [])
    if caes_units:
        uids = [u["uid"] for u in caes_units]
        P_c = model.add_var("P_caes_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        P_d = model.add_var("P_caes_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        E = model.add_var("E_caes", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        u_c = model.add_var("u_caes_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
        u_d = model.add_var("u_caes_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

        for unit in caes_units:
            uid = unit["uid"]
            p_nom = unit["power_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]
            
            total_cost = total_cost + st["om_power_wan_yuan_per_wan_kw_year"] * p_nom + st["om_energy_wan_yuan_per_wan_kwh_year"] * e_nom

            for t in range(T):
                model.add_constr(P_c[uid, t] <= p_nom * u_c[uid, t], name=f"caes_ch_max_{uid}_{t}")
                model.add_constr(P_d[uid, t] <= p_nom * u_d[uid, t], name=f"caes_dis_max_{uid}_{t}")
                model.add_constr(u_c[uid, t] + u_d[uid, t] <= 1, name=f"caes_mutex_{uid}_{t}")
                
                if t == 0:
                    model.add_constr(E[uid, t] == P_c[uid, t] * st["eta_charge"] - P_d[uid, t] / st["eta_discharge"], name=f"caes_soc_init_{uid}_{t}")
                else:
                    model.add_constr(E[uid, t] == E[uid, t-1] + P_c[uid, t] * st["eta_charge"] - P_d[uid, t] / st["eta_discharge"], name=f"caes_soc_bal_{uid}_{t}")
                if t == T - 1:
                    model.add_constr(E[uid, t] == e_nom * st["soc_min"], name=f"caes_soc_final_{uid}_{t}")
                    
                model.add_constr(E[uid, t] >= e_nom * st["soc_min"], name=f"caes_soc_min_{uid}_{t}")
                model.add_constr(E[uid, t] <= e_nom * st["soc_max"], name=f"caes_soc_max_{uid}_{t}")
                
                # 变动运维与补燃燃料成本
                total_cost = total_cost + P_c[uid, t] * st["vom_charge_wan_yuan_per_wan_kwh"] + P_d[uid, t] * st["vom_discharge_wan_yuan_per_wan_kwh"]
                if st.get("fuel_consumption_per_wan_kwh", 0.0) > 0:
                    total_cost = total_cost + P_d[uid, t] * st["fuel_consumption_per_wan_kwh"] * st["fuel_price_wan_yuan_per_unit"]

    return total_cost
