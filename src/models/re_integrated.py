# src/psopt/models/re_integrated.py
"""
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
    uids = [s["uid"] for s in stations]

    # 站内风电/光伏的对外输出与充电分配
    P_wind_out = model.add_var("P_fr_wind_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_wind_ch = model.add_var("P_fr_wind_ch", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_wind_curt = model.add_var("P_fr_wind_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    
    P_pv_out = model.add_var("P_fr_pv_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_pv_ch = model.add_var("P_fr_pv_ch", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_pv_curt = model.add_var("P_fr_pv_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    # 储能（以电池为主，抽蓄逻辑同理但此处略去抽蓄详细建模以控制篇幅，统一按电池）
    P_es_c = model.add_var("P_fr_es_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    P_es_d = model.add_var("P_fr_es_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    E_es = model.add_var("E_fr_es", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    u_es_c = model.add_var("u_fr_es_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    u_es_d = model.add_var("u_fr_es_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    # 对外净出力
    P_out = model.add_var("P_fr_out", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    total_cost = 0.0

    for st_data in stations:
        uid = st_data["uid"]
        st_type = st_data["type"]
        
        # 站内风光参数
        wind = st_data["wind"]
        pv = st_data["pv"]
        bat = st_data.get("battery", {})
        
        # 备注：删除grid_export_max_wan_kw和allow_grid_charge两个变量
        # grid_export_max = st_data["static"]["grid_export_max_wan_kw"]
        # allow_grid_charge = st_data["static"].get("allow_grid_charge", False) # 一般为 False

        # 固定运维成本
        total_cost = total_cost + wind.get("om_wan_yuan_per_wan_kw_year", 0.0) * wind["p_nom_wan_kw"]
        total_cost = total_cost + pv.get("om_wan_yuan_per_wan_kw_year", 0.0) * pv["p_nom_wan_kw"]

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
            model.add_constr(P_es_c[uid, t] <= bat.get("power_wan_kw", 0.0) * u_es_c[uid, t], name=f"fr_ch_max_{uid}_{t}")
            model.add_constr(P_es_d[uid, t] <= bat.get("power_wan_kw", 0.0) * u_es_d[uid, t], name=f"fr_dis_max_{uid}_{t}")
            model.add_constr(u_es_c[uid, t] + u_es_d[uid, t] <= 1, name=f"fr_ch_dis_mutex_{uid}_{t}")

            # 储能 SOC 平衡
            if t == 0:
                model.add_constr(E_es[uid, t] == P_es_c[uid, t] * bat.get("eta_charge", 0.95) - P_es_d[uid, t] / bat.get("eta_discharge", 0.95), name=f"fr_soc_init_{uid}_{t}")
            else:
                model.add_constr(
                    E_es[uid, t] == E_es[uid, t-1] * (1 - bat.get("self_discharge_per_h", 0.0)) + P_es_c[uid, t] * bat.get("eta_charge", 0.95) - P_es_d[uid, t] / bat.get("eta_discharge", 0.95),
                    name=f"fr_soc_bal_{uid}_{t}"
                )
            
            # SOC 上下限
            model.add_constr(E_es[uid, t] >= bat.get("energy_wan_kwh", 0.0) * bat.get("soc_min", 0.0), name=f"fr_soc_min_{uid}_{t}")
            model.add_constr(E_es[uid, t] <= bat.get("energy_wan_kwh", 0.0) * bat.get("soc_max", 1.0), name=f"fr_soc_max_{uid}_{t}")

            # 对外出力 = 风电直送 + 光伏直送 + 储能放电
            model.add_constr(P_out[uid, t] == P_wind_out[uid, t] + P_pv_out[uid, t] + P_es_d[uid, t], name=f"fr_out_bal_{uid}_{t}")
            
            # 并网点限制（删除）
            # if grid_export_max is not None:
            #     model.add_constr(P_out[uid, t] <= grid_export_max, name=f"fr_grid_max_{uid}_{t}")

            # 弃电惩罚
            total_cost = total_cost + P_wind_curt[uid, t] * wind.get("curtail_penalty_wan_yuan_per_wan_kwh", 0.0)
            total_cost = total_cost + P_pv_curt[uid, t] * pv.get("curtail_penalty_wan_yuan_per_wan_kwh", 0.0)

    return total_cost
