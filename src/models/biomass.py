# src/psopt/models/biomass.py
"""
生物质运行模型构建模块。
对应 PDF 2.1.3 节。
包含：由检修状态决定的出力约束、线性发电成本、年度最大允许发电量约束。
"""

from ..core.model import Model
from ..core.expr import Expr

def build_biomass(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建生物质约束与成本，返回成本表达式。"""
    bio_units = zone_data.get("biomass", {}).get("units", [])
    if not bio_units:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    uids = [u["uid"] for u in bio_units]

    # ==================== 1. 定义变量 ====================
    P = model.add_var("P_bio", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    u = model.add_var("u_bio", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    total_cost = 0.0

    # ==================== 2. 遍历机组构建约束与成本 ====================
    for unit in bio_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        maintenance_t = unit["timeseries"]["maintenance_t"]

        p_min = p_nom * st.get("p_min_ratio", 0.0)
        p_max = p_nom * (1 - st.get("p_max_derate_ratio", 0.0))
        
        fuel_cost_unit = st.get("fuel_cost_wan_yuan_per_wan_kwh", 0.0)
        annual_energy_max = st.get("annual_energy_max_yi_kwh", float('inf'))
        # 将亿千瓦时转为 万千瓦时 (1亿千瓦时 = 10000万千瓦时)
        annual_energy_max_wan_kwh = annual_energy_max * 10000.0 

        fom = st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
        total_cost = total_cost + fom

        # 用于累加年度发电量
        annual_energy_expr = 0.0

        for t in range(T):
            m_t = maintenance_t[t]
            
            # --- 约束1：运行状态与检修挂钩 (无经济启停) ---
            model.add_constr(u[uid, t] == 1 - m_t, name=f"bio_state_{uid}_{t}")

            # --- 约束2：出力上下限约束 ---
            model.add_constr(P[uid, t] >= p_min * u[uid, t], name=f"bio_pmin_{uid}_{t}")
            model.add_constr(P[uid, t] <= p_max * u[uid, t], name=f"bio_pmax_{uid}_{t}")

            # --- 成本累加 ---
            total_cost = total_cost + fuel_cost_unit * P[uid, t]
            
            # 累加发电量 (万千瓦 * h = 万千瓦时)
            annual_energy_expr = annual_energy_expr + P[uid, t] * dt

        # --- 约束3：年度发电量约束 ---
        if annual_energy_max_wan_kwh < float('inf'):
            model.add_constr(
                annual_energy_expr <= annual_energy_max_wan_kwh, 
                name=f"bio_annual_energy_{uid}"
            )

    return total_cost
