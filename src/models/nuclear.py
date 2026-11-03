# src/psopt/models/nuclear.py
"""
核电运行模型构建模块。
对应 PDF 2.4.1 节。
包含：由计划检修决定的运行状态、出力上下限、检修边界爬坡放松（大M法）、线性发电成本。
"""

from ..core.model import Model
from ..core.expr import Expr

def build_nuclear(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建核电约束与成本，返回成本表达式。"""
    nuc_units = zone_data.get("nuclear", {}).get("units", [])
    if not nuc_units:
        return 0.0

    T = sys_data["system"]["periods"]
    uids = [u["uid"] for u in nuc_units]

    # ==================== 1. 定义变量 ====================
    # P: 实际有功出力 (万千瓦)
    P = model.add_var("P_nuc", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    # u: 可运行状态。虽然是由检修计划外生给定，但建为变量以便统一处理
    u = model.add_var("u_nuc", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    total_cost = 0.0

    # ==================== 2. 遍历机组构建约束与成本 ====================
    for unit in nuc_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        maintenance_t = unit["timeseries"]["maintenance_t"]

        p_min = p_nom * st.get("p_min_ratio", 0.0)
        p_max = p_nom  # 额定出力即最大出力
        ramp_up = st.get("ramp_up_wan_kw_per_h", 0.0)
        ramp_down = st.get("ramp_down_wan_kw_per_h", 0.0)
        
        # 燃料成本与固定运维
        fuel_cost_unit = st.get("fuel_cost_wan_yuan_per_wan_kwh", 0.0)
        fom = st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
        total_cost = total_cost + fom

        # 大M参数，用于检修边界处的爬坡放松
        M = p_max 

        for t in range(T):
            # --- 约束1：运行状态由检修计划直接决定 ---
            # u_t = 1 - maintenance_t
            m_t = maintenance_t[t]
            model.add_constr(u[uid, t] == 1 - m_t, name=f"nuc_state_{uid}_{t}")

            # --- 约束2：出力上下限约束 ---
            model.add_constr(P[uid, t] >= p_min * u[uid, t], name=f"nuc_pmin_{uid}_{t}")
            model.add_constr(P[uid, t] <= p_max * u[uid, t], name=f"nuc_pmax_{uid}_{t}")

            # --- 约束3：检修边界处放松的爬坡约束（大M法） ---
            if t > 0:
                m_t_1 = maintenance_t[t-1]
                # 向上爬坡：如果时段 t 或 t-1 处于检修状态，则大 M 放开约束
                model.add_constr(
                    P[uid, t] - P[uid, t-1] <= ramp_up + M * (m_t + m_t_1), 
                    name=f"nuc_ramp_up_{uid}_{t}"
                )
                # 向下爬坡：同理
                model.add_constr(
                    P[uid, t-1] - P[uid, t] <= ramp_down + M * (m_t + m_t_1), 
                    name=f"nuc_ramp_down_{uid}_{t}"
                )

            # --- 目标成本累加 ---
            total_cost = total_cost + fuel_cost_unit * P[uid, t]

    return total_cost
