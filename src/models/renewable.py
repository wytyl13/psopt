# src/psopt/models/renewable.py
"""
新能源（风电、光伏）运行模型构建模块。
对应 PDF 2.3.1 与 2.3.2 节。
包含：实际出力与弃电的功率平衡约束、固定运维成本、弃电惩罚成本。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_renewable(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    T = sys_data["system"]["periods"]
    total_cost = 0.0

    # 统一处理风电与光伏
    for res_type in ["wind", "pv"]:
        farms = zone_data.get(res_type, {}).get("farms", [])
        if not farms:
            continue
            
        uids = [f["uid"] for f in farms]
        
        # P_act: 实际并网出力，P_curt: 弃电功率
        P_act = model.add_var(f"P_{res_type}_act", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
        P_curt = model.add_var(f"P_{res_type}_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

        for farm in farms:
            uid = farm["uid"]
            p_nom = farm["p_nom_wan_kw"]
            st = farm["static"]
            ts = farm["timeseries"]
            avail_t = ts["available_t"]
            
            om_cost = st.get("om_wan_yuan_per_wan_kw_year", 0.0)
            curt_penalty = st.get("curtail_penalty_wan_yuan_per_wan_kwh", 0.0)
            
            # 固定运维成本
            total_cost = total_cost + om_cost * p_nom
            
            for t in range(T):
                # 最大可用出力
                p_avail = avail_t[t]
                
                # --- 约束：实际出力 + 弃电 = 最大可用出力 ---
                model.add_constr(
                    P_act[uid, t] + P_curt[uid, t] == p_avail,
                    name=f"{res_type}_balance_{uid}_{t}"
                )
                
                # --- 成本：弃电惩罚 ---
                total_cost = total_cost + P_curt[uid, t] * curt_penalty

    return total_cost
