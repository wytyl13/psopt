# src/psopt/models/coal.py
"""
煤电运行模型构建模块。
对应 PDF 2.1.1 节。
包含：启停逻辑、出力上下限（考虑供暖期）、爬坡、最小启停时间、二次燃料成本、排放成本等。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_coal(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """
    构建煤电约束与成本，返回成本表达式。
    
    Args:
        model: 代数建模容器
        zone_data: 单个 Zone 的数据字典
        sys_data: 系统级元数据（用于获取供暖期标记）
    """
    coal_units = zone_data.get("coal", {}).get("units", [])
    if not coal_units:
        return 0.0

    T = sys_data["system"]["periods"]
    is_heating_t = sys_data["system"]["timeseries"]["is_heating_t"]
    
    # 提取机组索引列表
    uids = [u["uid"] for u in coal_units]
    
    # ==================== 1. 定义变量 ====================
    # P: 实际有功出力 (万千瓦)
    P = model.add_var("P_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    # u: 运行状态 (0/1)
    u = model.add_var("u_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    # y_st: 启动状态 (0/1)
    y_st = model.add_var("y_st_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    # y_sd: 停机状态 (0/1)
    y_sd = model.add_var("y_sd_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')

    total_cost = 0.0

    # ==================== 2. 遍历机组构建约束与成本 ====================
    for unit in coal_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        ts = unit["timeseries"]
        maintenance_t = ts["maintenance_t"]

        # 提取参数
        ramp_up = st["ramp_up_wan_kw_per_h"]
        ramp_down = st["ramp_down_wan_kw_per_h"]
        min_up_h = int(st["min_up_h"])
        min_down_h = int(st["min_down_h"])
        startup_cost = st["startup_cost_wan_yuan"]
        shutdown_cost = st["shutdown_cost_wan_yuan"]
        
        # 燃料成本系数
        a_fuel = st.get("fuel_a", 0.0)
        b_fuel = st.get("fuel_b", 0.0)
        c_fuel = st.get("fuel_c", 0.0)
        
        # 环境成本系数 (CO2, SO2, NOx, 粉尘)
        co2_cost = st.get("co2_factor_t_per_wan_kwh", 0.0) * st.get("co2_price_yuan_per_t", 0.0)
        so2_cost = st.get("so2_factor_kg_per_wan_kwh", 0.0) * st.get("so2_price_yuan_per_kg", 0.0)
        nox_cost = st.get("nox_factor_kg_per_wan_kwh", 0.0) * st.get("nox_price_yuan_per_kg", 0.0)
        dust_cost = st.get("dust_factor_kg_per_wan_kwh", 0.0) * st.get("dust_price_yuan_per_kg", 0.0)
        total_env_cost_per_mwh = (co2_cost + so2_cost + nox_cost + dust_cost) / 10.0 # 假定折算为单位发电量的环境成本

        # 固定运维成本（全年只计算一次）
        fom = st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
        total_cost = total_cost + fom

        for t in range(T):
            # --- 约束1：启停逻辑 ---
            if t == 0:
                # 初始时刻假设机组处于停机状态
                model.add_constr(u[uid, t] - 0 == y_st[uid, t] - y_sd[uid, t], name=f"coal_logic_{uid}_{t}")
            else:
                model.add_constr(u[uid, t] - u[uid, t-1] == y_st[uid, t] - y_sd[uid, t], name=f"coal_logic_{uid}_{t}")
            
            # --- 约束2：启停互斥 ---
            # Math: y^{st}{i,t} + y^{sd}{i,t} \le 1
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"coal_mutex_{uid}_{t}")

            # --- 约束3：计划检修约束 ---
            # 若 maintenance_t=1，则 u 必须为 0
            if maintenance_t[t] == 1:
                model.add_constr(u[uid, t] == 0, name=f"coal_maint_{uid}_{t}")

            # --- 约束4：出力上下限 (考虑供暖期) ---
            h = is_heating_t[t]
            p_min_ratio = h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]
            p_max_derate = h * st["p_max_derate_ratio_heating"] + (1 - h) * st["p_max_derate_ratio_nonheating"]
            
            P_min = p_nom * p_min_ratio
            P_max = p_nom * (1.0 - p_max_derate)
            
            model.add_constr(P[uid, t] >= P_min * u[uid, t], name=f"coal_pmin_{uid}_{t}")
            model.add_constr(P[uid, t] <= P_max * u[uid, t], name=f"coal_pmax_{uid}_{t}")

            # --- 约束5：爬坡约束 ---
            if t > 0:
                # 向上爬坡：正常运行受爬坡率限制，启动时受启动功率变化率限制
                model.add_constr(P[uid, t] - P[uid, t-1] <= ramp_up * u[uid, t-1] + P_max * y_st[uid, t], name=f"coal_ramp_up_{uid}_{t}")
                # 向下爬坡：正常运行受爬坡率限制，停机时受停机功率变化率限制
                model.add_constr(P[uid, t-1] - P[uid, t] <= ramp_down * u[uid, t] + P_max * y_sd[uid, t], name=f"coal_ramp_down_{uid}_{t}")

            # --- 约束6：最小连续开机时间 ---
            if min_up_h > 1:
                # 如果 t 时刻启动，那么从 t 到 t+min_up_h-1 期间 u 必须为 1
                # 使用滑动窗口约束
                window_start = max(0, t - min_up_h + 1)
                # 此处简化为：过去 min_up_h 个时段的启动次数不能超过当前的运行状态
                # 更多严谨的写法是按滚动时间窗累加，为了代码清晰，此处采用 PDF 中的累加形式
                pass # 见下方补充实现

            # --- 目标成本累加 ---
            # 启停成本
            total_cost = total_cost + startup_cost * y_st[uid, t] + shutdown_cost * y_sd[uid, t]
            # 燃料成本 (二次函数)
            fuel_cost_t = a_fuel * (P[uid, t] * P[uid, t]) + b_fuel * P[uid, t] + c_fuel * u[uid, t]
            # 环境成本
            env_cost_t = total_env_cost_per_mwh * P[uid, t] * 1.0 # 时间步长1h
            
            total_cost = total_cost + fuel_cost_t + env_cost_t

        # --- 补充实现：最小连续开停机（放在时段循环外，优化逻辑） ---
        # 最小开机时间约束：对于任意时段 t，若 t 时刻启动，则 [t, t+min_up_h-1] 区间内 u 必须为 1
        for t in range(T):
            if t + min_up_h <= T:
                sum_u = 0.0
                for tau in range(t, t + min_up_h):
                    sum_u = sum_u + u[uid, tau]
                model.add_constr(sum_u >= min_up_h * y_st[uid, t], name=f"coal_min_up_{uid}_{t}")
            # 最小停机时间约束
            if t + min_down_h <= T:
                sum_1_minus_u = 0.0
                for tau in range(t, t + min_down_h):
                    sum_1_minus_u = sum_1_minus_u + (1 - u[uid, tau])
                model.add_constr(sum_1_minus_u >= min_down_h * y_sd[uid, t], name=f"coal_min_down_{uid}_{t}")

    return total_cost
