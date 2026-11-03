# src/psopt/models/load.py
"""
负荷侧协同模型构建模块。
对应 PDF 2.6 节。
包含：企业级需求响应（可削减/可转移）、失负荷惩罚、修正后实际负荷的计算。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_load_and_dr(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """
    构建负荷侧与需求响应约束，返回成本表达式。
    """
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    
    # 获取该分区的负荷曲线和失负荷参数
    load_data = zone_data["load"]
    st = load_data["static"]
    ts = load_data["timeseries"]
    base_load_t = ts["p_load_wan_kw_t"]
    
    shed_penalty = st["shed_penalty_wan_yuan_per_wan_kwh"]
    max_shed_ratio = st["max_shed_ratio"]
    
    # ==================== 1. 失负荷变量与约束 ====================
    P_shed = model.add_var("P_shed", index_set=[(t,) for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    
    total_cost = 0.0
    
    for t in range(T):
        # 失负荷上限约束
        if max_shed_ratio is not None:
            model.add_constr(P_shed[(t,)] <= max_shed_ratio * base_load_t[t], name=f"shed_max_{t}")
        # 失负荷成本
        total_cost = total_cost + P_shed[(t,)] * shed_penalty

    # ==================== 2. 企业级需求响应 ====================
    companies = zone_data.get("demand_response", {}).get("companies", [])
    
    # 汇总该分区中所有企业的总调减功率，用于修正负荷
    total_cut_t = {t: 0.0 for t in range(T)}
    total_shift_out_t = {t: 0.0 for t in range(T)}
    total_shift_in_t = {t: 0.0 for t in range(T)}

    for comp in companies:
        uid = comp["uid"]
        comp_type = comp["type"]
        cst = comp["static"]
        cts = comp["timeseries"]
        avail_t = cts["available_t"]
        
        max_potential = cst["max_potential_wan_kw"]
        min_duration = int(cst.get("min_response_duration_h", 1))
        max_duration = int(cst.get("max_response_duration_h", T))
        
        if comp_type == "cut":
            # ---- 可削减负荷模型 ----
            P_cut = model.add_var("P_dr_cut", index_set=[(uid, t) for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
            # y_cut[t] 表示企业是否在 t 时刻响应
            y_cut = model.add_var("y_dr_cut", index_set=[(uid, t) for t in range(T)], lb=0.0, ub=1.0, vtype='B')
            # z_cut[t] 表示企业是否在 t 时刻开始一次响应 (启动)
            z_cut = model.add_var("z_dr_cut", index_set=[(uid, t) for t in range(T)], lb=0.0, ub=1.0, vtype='B')

            for t in range(T):
                # 若不可用，则不能响应
                if avail_t[t] == 0:
                    model.add_constr(y_cut[uid, t] == 0, name=f"dr_avail_{uid}_{t}")
                
                # 响应功率与状态变量绑定
                model.add_constr(P_cut[uid, t] <= max_potential * y_cut[uid, t], name=f"dr_cut_max_{uid}_{t}")
                
                # 响应状态启停逻辑
                if t == 0:
                    model.add_constr(z_cut[uid, t] >= y_cut[uid, t], name=f"dr_start_{uid}_{t}")
                else:
                    model.add_constr(z_cut[uid, t] >= y_cut[uid, t] - y_cut[uid, t-1], name=f"dr_start_{uid}_{t}")

                # 最低连续响应时长约束
                if min_duration > 1:
                    if t + min_duration <= T:
                        sum_y = 0.0
                        for tau in range(t, t + min_duration):
                            sum_y = sum_y + y_cut[uid, tau]
                        model.add_constr(sum_y >= min_duration * z_cut[uid, t], name=f"dr_min_dur_{uid}_{t}")
                        
                # 最高连续响应时长约束 (简化版：滑动窗口内响应次数受限)
                if max_duration < T:
                    if t + max_duration < T:
                        sum_y = 0.0
                        for tau in range(t, t + max_duration + 1):
                            sum_y = sum_y + y_cut[uid, tau]
                        model.add_constr(sum_y <= max_duration, name=f"dr_max_dur_{uid}_{t}")

                # 成本累加
                total_cost = total_cost + P_cut[uid, t] * cst["cost_wan_yuan_per_wan_kwh"]

                total_cut_t[t] = total_cut_t[t] + P_cut[uid, t]

            # 单日最大削减电量约束
            daily_max = cst.get("daily_cut_max_yi_kwh", None)
            if daily_max is not None:
                # 将亿千瓦时转为万千瓦时
                daily_max_wan = daily_max * 10000.0
                for day in range(0, T, 24):
                    day_sum = 0.0
                    for t in range(day, min(day + 24, T)):
                        day_sum = day_sum + P_cut[uid, t] * dt
                    model.add_constr(day_sum <= daily_max_wan, name=f"dr_daily_max_{uid}_{day}")

            # 年度最大削减电量约束
            annual_max = cst.get("annual_cut_max_yi_kwh", None)
            if annual_max is not None:
                annual_max_wan = annual_max * 10000.0
                year_sum = 0.0
                for t in range(T):
                    year_sum = year_sum + P_cut[uid, t] * dt
                model.add_constr(year_sum <= annual_max_wan, name=f"dr_annual_max_{uid}")

        elif comp_type == "shift":
            # ---- 可转移负荷模型 (暂不展开复杂时间窗，仅提供占位) ----
            # 若前端传入数据，后续可在此扩展。为保持模型总电量守恒，此处暂不加变量进入总平衡。
            # 提示：如启用，需构建 P_shift_out 与 P_shift_in 变量，并用等式约束保证总电量守恒。
            pass

    # ==================== 3. 实际负荷计算 (提供给功率平衡使用) ====================
    # 修正负荷 = 原始负荷 - 需求响应削减 - 可转移转出 + 可转移转入
    actual_load = model.add_var("actual_load", index_set=[(t,) for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    for t in range(T):
        model.add_constr(
            actual_load[(t,)] == base_load_t[t] - total_cut_t[t] - total_shift_out_t[t] + total_shift_in_t[t],
            name=f"load_balance_{t}"
        )

    return total_cost
