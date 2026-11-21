# src/psopt/models/renewable.py
"""
风电、光伏运行模型。

对应 MATLAB §3.7、§3.8 的风光出力约束和 §4.7、§4.8 的成本。
PSOPT 保留场站索引 i，同分区、同资源类型的场站求和对应 MATLAB 分区口径。
功率单位为万千瓦，电量为万千瓦时，成本为万元。
"""

from ..core.model import Model
from ..core.expr import Expr, sum_exprs


def build_renewable(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建风光出力约束，返回纳入系统总成本的目标项。"""
    system = sys_data["system"]
    T = system["periods"]
    dt = system["timestep_h"]
    # 折算比例 α = T·Δt / H_ref。旧输入未提供 H_ref 时按原口径计一次固定运维。
    reference_hours = system.get("static", {}).get("fixed_cost_reference_hours", T * dt)
    fixed_cost_ratio = T * dt / reference_hours
    total_cost = 0.0
    cost_items = []  # O(N²) 链式累加改列表收集，循环后 sum_exprs 二分合并（2026-11-22）

    for res_type in ("wind", "pv"):
        farms = zone_data.get(res_type, {}).get("farms", [])
        if not farms:
            continue

        farm_hours = [(farm["uid"], t) for farm in farms for t in range(T)]
        # P_act[i,t] ≥ 0 为实际并网出力，P_curt[i,t] ≥ 0 为弃风或弃光功率，均为连续量。
        P_act = model.add_var(f"P_{res_type}_act", index_set=farm_hours, lb=0.0, vtype="C")
        P_curt = model.add_var(f"P_{res_type}_curt", index_set=farm_hours, lb=0.0, vtype="C")

        for farm in farms:
            uid = farm["uid"]
            p_nom = farm["p_nom_wan_kw"]
            st = farm["static"]
            # JSON 传入 P_avail[i,t]，即已按装机换算的可用功率。
            avail_t = farm["timeseries"]["available_t"]
            om_cost = st["om_wan_yuan_per_wan_kw_year"]
            # MATLAB 的陆风、海风共用弃风单价，转换时将同一单价填入对应场站。
            curt_penalty = st["curtail_penalty_wan_yuan_per_wan_kwh"]

            # 固定运维 C_FOM[i] = c_FOM[i]·P_nom[i]·α，每个场站计取一次。
            cost_items.append(om_cost * p_nom * fixed_cost_ratio)

            for t in range(T):
                # 出力分解 P_act[i,t] + P_curt[i,t] = P_avail[i,t]。
                model.add_constr(
                    P_act[uid, t] + P_curt[uid, t] == avail_t[t],
                    name=f"{res_type}_balance_{uid}_{t}",
                )
                # 弃电成本 C_curt[i] = Σ_t c_curt[i]·P_curt[i,t]·Δt。
                cost_items.append(P_curt[uid, t] * curt_penalty * dt)

    # 风光目标项 Σ_i (C_FOM[i] + C_curt[i]) 纳入系统总成本最小化。
    total_cost = sum_exprs(cost_items)
    return total_cost
