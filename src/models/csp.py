"""光热电站运行模型，对应模型文档 2.4.2 节。"""

from ..core.expr import Expr
from ..core.model import Model


def build_csp(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建集热场、储热系统和汽轮机约束，返回光热运行成本。"""
    units = zone_data.get("csp", {}).get("units", [])
    if not units:
        return 0.0

    system = sys_data["system"]
    T = system["periods"]
    dt = system["timestep_h"]
    # 固定运维折算比例 α = T × Δt / H_ref。
    fixed_cost_ratio = T * dt / system["static"]["fixed_cost_reference_hours"]
    unit_ids = [unit["uid"] for unit in units]
    idx = [(uid, t) for uid in unit_ids for t in range(T)]

    # 连续变量
    P = model.add_var("P_csp", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    Q_pg = model.add_var("Q_csp_ps", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    Q_in = model.add_var("Q_csp_in", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    Q_out = model.add_var("Q_csp_out", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    Q_curt = model.add_var("Q_csp_curt", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")
    E = model.add_var("E_csp_hs", index_set=idx, lb=0.0, ub=float("inf"), vtype="C")

    # E₀ ≥ 0 和 P₀ ≥ 0 分别为仿真开始前的储热量和汽轮机出力，由求解器确定。
    E_initial = model.add_var("E_csp_hs_initial", index_set=unit_ids, lb=0.0, vtype="C")
    P_initial = model.add_var("P_csp_initial", index_set=unit_ids, lb=0.0, vtype="C")
    # u₀ ∈ {0, 1} 为仿真开始前的在线状态。单独登记在首窗口的第 0 列。
    u_initial = model.add_var("u_csp_initial", index_set=[(uid, 0) for uid in unit_ids], ub=1.0, vtype="B")

    # u_ch,t ∈ {0, 1}，1 允许充热，0 允许放热，两种状态均可令热流为零。
    u_ch = model.add_var("u_csp_ch", index_set=idx, lb=0.0, ub=1.0, vtype="B")
    # 汽轮机在线、启动、停机状态。
    u = model.add_var("u_csp_sp", index_set=idx, lb=0.0, ub=1.0, vtype="B")
    y_st = model.add_var("y_st_csp", index_set=idx, lb=0.0, ub=1.0, vtype="B")
    y_sd = model.add_var("y_sd_csp", index_set=idx, lb=0.0, ub=1.0, vtype="B")

    total_cost = 0.0

    for unit in units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        dni = unit["timeseries"]["dni_w_per_m2_t"]
        E0 = E_initial[(uid,)]
        P0 = P_initial[(uid,)]
        u0 = u_initial[uid, 0]

        eta_power = st["thermal_to_power_efficiency"]
        eta_in = st["tes_charge_efficiency"]
        eta_out = st["tes_discharge_efficiency"]
        E_min = st["tes_capacity_wan_kwh"] * st["tes_soc_min"]
        E_max = st["tes_capacity_wan_kwh"] * st["tes_soc_max"]
        retention = (1.0 - st["tes_heat_loss_per_h"]) ** dt
        p_min = p_nom * st["turbine_p_min_ratio"]
        ramp_up = st["ramp_up_wan_kw_per_h"] * dt
        ramp_down = st["ramp_down_wan_kw_per_h"] * dt

        # 期初储热量与各时段末使用同一范围：E_min ≤ E₀ ≤ E_max。
        model.add_constr(E0 >= E_min, name=f"csp_initial_storage_min_{uid}")
        model.add_constr(E0 <= E_max, name=f"csp_initial_storage_max_{uid}")

        # 期初出力受在线状态约束：P_min × u₀ ≤ P₀ ≤ P_max × u₀。
        model.add_constr(P0 >= p_min * u0, name=f"csp_initial_power_min_{uid}")
        model.add_constr(P0 <= p_nom * u0, name=f"csp_initial_power_max_{uid}")

        # 周期固定运维费用 C_fom = c_fom × P_max × α，单位为万元。
        fom = st["fom_wan_yuan_per_wan_kw_year"]
        total_cost += fom * p_nom * fixed_cost_ratio

        for t in range(T):
            # 集热场约束
            Q_sf = st["solar_multiple"] * p_nom / eta_power * dni[t] / st["dni_ref_w_per_m2"]
            # Python 的 t=0 是首个调度时段，前值取独立的期初边界变量。
            E_prev = E0 if t == 0 else E[uid, t - 1]
            P_prev = P0 if t == 0 else P[uid, t - 1]
            u_prev = u0 if t == 0 else u[uid, t - 1]

            # 储热递推：E_t = retention × E_{t-1} + η_in × Q_in,t × Δt - Q_out,t × Δt / η_out。
            model.add_constr(E[uid, t] == E_prev * retention + eta_in * Q_in[uid, t] * dt - Q_out[uid, t] / eta_out * dt, name=f"csp_storage_balance_{uid}_{t}")

            # 储热量下限约束
            model.add_constr(E[uid, t] >= E_min, name=f"csp_storage_min_{uid}_{t}")

            # 储热量上限约束
            model.add_constr(E[uid, t] <= E_max, name=f"csp_storage_max_{uid}_{t}")

            # 最大充热功率：Q_in,t ≤ Q_in,max × u_ch,t。
            model.add_constr(Q_in[uid, t] <= st["tes_charge_max_wan_kw"] * u_ch[uid, t], name=f"csp_charge_max_{uid}_{t}")

            # 放热状态为充热状态的补值：Q_out,t ≤ Q_out,max × (1 - u_ch,t)。
            model.add_constr(Q_out[uid, t] <= st["tes_discharge_max_wan_kw"] * (1 - u_ch[uid, t]), name=f"csp_discharge_max_{uid}_{t}")

            # 储热仅接收当期集热场供热：Q_in,t ≤ Q_sf,t。
            model.add_constr(Q_in[uid, t] <= Q_sf, name=f"csp_charge_solar_limit_{uid}_{t}")

            # 进入汽轮机的热功率平衡约束
            model.add_constr(Q_pg[uid, t] == Q_sf - Q_curt[uid, t] - Q_in[uid, t] + Q_out[uid, t], name=f"csp_heat_balance_{uid}_{t}")

            # 热电转换约束
            model.add_constr(P[uid, t] == eta_power * Q_pg[uid, t], name=f"csp_power_conversion_{uid}_{t}")

            # 汽轮机启停状态转换约束
            model.add_constr(u[uid, t] - u_prev == y_st[uid, t] - y_sd[uid, t], name=f"csp_unit_commitment_{uid}_{t}")

            # 启停互斥约束
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"csp_start_stop_mutex_{uid}_{t}")

            # 汽轮机最小稳定出力约束
            model.add_constr(P[uid, t] >= p_min * u[uid, t], name=f"csp_power_min_{uid}_{t}")

            # 汽轮机最大技术出力约束
            model.add_constr(P[uid, t] <= p_nom * u[uid, t], name=f"csp_power_max_{uid}_{t}")

            # 向上爬坡：P_t - P_{t-1} ≤ RU × u_{t-1} + P_max × (1 - u_{t-1})。
            # 前一时段停机时，以额定出力 P_max 作为启动变化上限。
            model.add_constr(
                P[uid, t] - P_prev <= ramp_up * u_prev + p_nom * (1 - u_prev),
                name=f"csp_ramp_up_{uid}_{t}",
            )

            # 向下爬坡：P_{t-1} - P_t ≤ RD × u_t + P_max × (1 - u_t)。
            # 当前时段停机时，以额定出力 P_max 作为停机变化上限。
            model.add_constr(
                P_prev - P[uid, t] <= ramp_down * u[uid, t] + p_nom * (1 - u[uid, t]),
                name=f"csp_ramp_down_{uid}_{t}",
            )

            # 可变运行维护成本
            total_cost += st["vom_wan_yuan_per_wan_kwh"] * P[uid, t] * dt

        # 期末储热量回到优化得到的期初值：E_T = E₀。
        model.add_constr(E[uid, T - 1] == E0, name=f"csp_storage_cycle_{uid}")

    return total_cost
