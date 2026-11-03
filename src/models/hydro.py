# src/psopt/models/hydro.py
"""
常规水电运行模型构建模块。
对应 PDF 2.1.4 (径流式) 与 2.1.5 (库容式)。
包含：径流式强迫/预想出力约束；库容式周期电量约束、备用约束及弃水惩罚。
"""
from ..core.model import Model
from ..core.expr import Expr
import calendar
import datetime

def build_hydro(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建水电约束与成本，返回成本表达式。"""
    hydro_units = zone_data.get("hydro", {}).get("units", [])
    if not hydro_units:
        return 0.0

    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    year = sys_data["system"]["year"]
    uids = [u["uid"] for u in hydro_units]

    # ==================== 1. 定义变量 ====================
    P = model.add_var("P_hydro", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    # 库容式水电的备用容量 (径流式默认为 0)
    R = model.add_var("R_hydro", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    total_cost = 0.0

    # 辅助函数：生成每个小时所属的“调节周期”索引 (用于库容式水量约束)
    # 根据 regulation_period 返回一个列表，长度 T，元素为周期编号 0,1,2...
    def get_period_indices(period_type: str) -> list:
        indices = []
        current_time = datetime.datetime(year, 1, 1)
        if period_type == "month":
            current_period = 0
            for _ in range(T):
                indices.append(current_period)
                current_time += datetime.timedelta(hours=dt)
                if current_time.month != (current_time - datetime.timedelta(hours=dt)).month:
                    current_period += 1
        elif period_type == "season":
            # 简化为四季：1-3, 4-6, 7-9, 10-12
            current_period = 0
            for _ in range(T):
                indices.append(current_period)
                current_time += datetime.timedelta(hours=dt)
                if current_time.month in [4, 7, 10, 1] and current_time.day == 1 and current_time.hour == 0:
                    current_period += 1
        else: # week 或默认
            for t in range(T):
                indices.append(t // (24 * 7))
        return indices

    # ==================== 2. 遍历机组构建约束与成本 ====================
    for unit in hydro_units:
        uid = unit["uid"]
        unit_type = unit["type"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        ts = unit["timeseries"]

        forced_t = ts["forced_output_wan_kw_t"]
        expected_t = ts["expected_output_wan_kw_t"]
        
        fom = st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
        total_cost = total_cost + fom

        if unit_type == "ror":
            # ---------------- 径流式水电逻辑 ----------------
            for t in range(T):
                # 径流式出力被固定在强迫出力（或等于预想出力）
                # 根据 PDF，P_for <= P <= P_exp，且通常 P_for = P_exp
                model.add_constr(P[uid, t] >= forced_t[t], name=f"hydro_ror_pmin_{uid}_{t}")
                model.add_constr(P[uid, t] <= expected_t[t], name=f"hydro_ror_pmax_{uid}_{t}")
                # 径流式不提供备用
                model.add_constr(R[uid, t] == 0, name=f"hydro_ror_r_{uid}_{t}")
        
        elif unit_type == "res":
            # ---------------- 库容式水电逻辑 ----------------
            period_type = st.get("regulation_period", "month")
            period_energy = ts["period_energy_wan_kwh"]
            curtail_penalty = st.get("curtail_water_penalty_wan_yuan_per_wan_kwh", 0.0)
            
            # 映射每个小时到周期索引
            period_indices = get_period_indices(period_type)
            num_periods = max(period_indices) + 1 if period_indices else 0

            # 为每个周期定义弃水变量
            E_curt = model.add_var(
                f"E_hydro_curt_{uid}", 
                index_set=[(uid, s) for s in range(num_periods)],
                lb=0.0, ub=float('inf'), vtype='C'
            )

            for t in range(T):
                # 出力与备用约束
                model.add_constr(P[uid, t] >= forced_t[t], name=f"hydro_res_pmin_{uid}_{t}")
                model.add_constr(P[uid, t] + R[uid, t] <= expected_t[t], name=f"hydro_res_pmax_{uid}_{t}")

            # 周期电量与弃水约束
            for s in range(num_periods):
                # 提取周期 s 包含的所有时段
                times_in_period = [t for t, p_idx in enumerate(period_indices) if p_idx == s]
                
                # 累加实际发电与备用电量（P + R 需要消耗水能）
                period_gen_expr = 0.0
                for t in times_in_period:
                    period_gen_expr = period_gen_expr + (P[uid, t] + R[uid, t]) * dt
                
                # 周期可发电量 (假设传入的数据已经对应了各个周期)
                if s < len(period_energy):
                    E_avail = period_energy[s]
                else:
                    E_avail = 0.0 # 数据不够时按 0 处理
                
                # 等式约束：弃水电量 = 可发电量 - 实际消耗水能的发电量
                model.add_constr(
                    E_curt[uid, s] == E_avail - period_gen_expr,
                    name=f"hydro_res_balance_{uid}_{s}"
                )
                
                # 成本累加：弃水惩罚
                total_cost = total_cost + E_curt[uid, s] * curtail_penalty

    return total_cost
