# src/psopt/models/csp.py
"""
光热电站运行模型构建模块。
对应 PDF 2.4.2 节。
包含：集热场热功率、储热系统平衡与互斥、汽轮机启停与出力约束、热平衡、各项成本。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_csp(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    csp_units = zone_data.get("csp", {}).get("units", [])
    if not csp_units:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    uids = [u["uid"] for u in csp_units]

    # 变量定义
    P = model.add_var("P_csp", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    Q_ps = model.add_var("Q_csp_ps", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 进汽轮机热功率
    Q_in = model.add_var("Q_csp_in", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 储热充热
    Q_out = model.add_var("Q_csp_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 储热放热
    Q_curt = model.add_var("Q_csp_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 弃热
    E_hs = model.add_var("E_csp_hs", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 储热量
    
    # 状态变量
    u_ch = model.add_var("u_csp_ch", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    u_dis = model.add_var("u_csp_dis", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    u_sp = model.add_var("u_csp_sp", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_st = model.add_var("y_st_csp", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_sd = model.add_var("y_sd_csp", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    total_cost = 0.0

    for unit in csp_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        ts = unit["timeseries"]
        dni_t = ts["dni_w_per_m2_t"]
        maint_t = ts["maintenance_t"]

        # 参数
        sm = st["solar_multiple"]
        eta_sf = st["collector_efficiency"]
        eta_sp = st["thermal_to_power_efficiency"]
        
        tes_cap = st["tes_capacity_wan_kwh"]
        tes_in_max = st["tes_charge_max_wan_kw"]
        tes_out_max = st["tes_discharge_max_wan_kw"]
        eta_in = st["tes_charge_efficiency"]
        eta_out = st["tes_discharge_efficiency"]
        loss_rate = st["tes_heat_loss_per_h"]
        soc_min = st["tes_soc_min"]
        soc_max = st["tes_soc_max"]
        
        turbine_p_min = p_nom * st["turbine_p_min_ratio"]
        ramp_up = st["ramp_up_wan_kw_per_h"]
        ramp_down = st["ramp_down_wan_kw_per_h"]
        cost_st = st["startup_cost_wan_yuan"]
        cost_sd = st["shutdown_cost_wan_yuan"]
        
        vom = st["vom_wan_yuan_per_wan_kwh"]
        curt_penalty = st["curtail_heat_penalty_wan_yuan_per_wan_kwh"]
        
        total_cost = total_cost + st["fom_wan_yuan_per_wan_kw_year"] * p_nom

        for t in range(T):
            # --- 1. 集热场输出 (标幺直接乘) ---
            Q_sf = sm * (p_nom / eta_sp) * (dni_t[t] / st["dni_ref_w_per_m2"]) # 简化的集热场输出
            
            # --- 2. 储热系统平衡 ---
            if t == 0:
                # 初始储热假设为0，或按需求设置
                model.add_constr(E_hs[uid, t] == Q_in[uid, t] * eta_in - Q_out[uid, t] / eta_out, name=f"csp_tes_init_{uid}_{t}")
            else:
                model.add_constr(
                    E_hs[uid, t] == E_hs[uid, t-1] * (1 - loss_rate) + Q_in[uid, t] * eta_in - Q_out[uid, t] / eta_out,
                    name=f"csp_tes_bal_{uid}_{t}"
                )
            
            # 周期性约束：期末等于期初
            if t == T - 1:
                model.add_constr(E_hs[uid, t] == 0, name=f"csp_tes_final_{uid}_{t}")

            # --- 3. 储热容量及充放功率约束 ---
            model.add_constr(E_hs[uid, t] >= tes_cap * soc_min, name=f"csp_tes_socmin_{uid}_{t}")
            model.add_constr(E_hs[uid, t] <= tes_cap * soc_max, name=f"csp_tes_socmax_{uid}_{t}")
            model.add_constr(Q_in[uid, t] <= tes_in_max * u_ch[uid, t], name=f"csp_qin_max_{uid}_{t}")
            model.add_constr(Q_out[uid, t] <= tes_out_max * u_dis[uid, t], name=f"csp_qout_max_{uid}_{t}")
            # 充放互斥
            model.add_constr(u_ch[uid, t] + u_dis[uid, t] <= 1, name=f"csp_chdis_{uid}_{t}")

            # --- 4. 热功率平衡 ---
            model.add_constr(Q_ps[uid, t] == Q_sf - Q_curt[uid, t] - Q_in[uid, t] + Q_out[uid, t], name=f"csp_heat_bal_{uid}_{t}")
            model.add_constr(Q_ps[uid, t] >= 0, name=f"csp_qps_pos_{uid}_{t}")

            # --- 5. 汽轮机发电出力及启停 ---
            model.add_constr(P[uid, t] == eta_sp * Q_ps[uid, t], name=f"csp_power_{uid}_{t}")
            
            if t == 0:
                model.add_constr(u_sp[uid, t] - 0 == y_st[uid, t] - y_sd[uid, t], name=f"csp_sp_logic_{uid}_{t}")
            else:
                model.add_constr(u_sp[uid, t] - u_sp[uid, t-1] == y_st[uid, t] - y_sd[uid, t], name=f"csp_sp_logic_{uid}_{t}")
            
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"csp_sp_mutex_{uid}_{t}")
            
            if maint_t[t] == 1:
                model.add_constr(u_sp[uid, t] == 0, name=f"csp_sp_maint_{uid}_{t}")

            model.add_constr(P[uid, t] >= turbine_p_min * u_sp[uid, t], name=f"csp_pmin_{uid}_{t}")
            model.add_constr(P[uid, t] <= p_nom * u_sp[uid, t], name=f"csp_pmax_{uid}_{t}")

            # 爬坡
            if t > 0:
                model.add_constr(P[uid, t] - P[uid, t-1] <= ramp_up * u_sp[uid, t-1] + p_nom * y_st[uid, t], name=f"csp_ramp_up_{uid}_{t}")
                model.add_constr(P[uid, t-1] - P[uid, t] <= ramp_down * u_sp[uid, t] + p_nom * y_sd[uid, t], name=f"csp_ramp_dn_{uid}_{t}")

            # 成本
            total_cost = total_cost + vom * P[uid, t] + curt_penalty * Q_curt[uid, t] + cost_st * y_st[uid, t] + cost_sd * y_sd[uid, t]

    return total_cost
