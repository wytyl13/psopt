# src/psopt/models/coal.py
"""
煤电运行模型构建模块。
对应 PDF 2.1.1 节。
包含：启停逻辑、出力上下限（考虑供暖期）、爬坡、最小启停时间、二次燃料成本、排放成本等。
热备用（旋转备用）：在线机组（煤电、气电、库容水电、抽蓄、电池）提供
冷备用：停机且非检修机组（只有煤电和气电）
"""
from ..core.model import Model
from ..core.expr import Expr


def build_coal(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """
    构建煤电约束与成本，返回成本表达式。只处理单个分区，后续处理多个分区的时候，uid跨分区要唯一
    因为变量键 (uid, t) 不带分区。
    
    Args:
        model: 代数建模容器
        zone_data: 单个 Zone 的数据字典
        sys_data: 系统级元数据（用于获取供暖期标记）
    """
    
    # ─────────────────────────────────────────────────────────────────────────────
    # 1. 输入数据：
    # - 机组数据：coal_units 机组配置信息 (num_units,), [{"uid": "", "p_nom_wan_kw": "", "static": {}, "timeseries": {"maintenance_t": []}}, {}, ...]
    # - 求解时段：T 标量
    # - 供暖期状态：is_heating_t binary (8760,)
    # - 机组uid列表：uids str (num_units,)
    # ─────────────────────────────────────────────────────────────────────────────
    
    coal_units = zone_data.get("coal", {}).get("units", [])
    if not coal_units:
        return 0.0

    T = sys_data["system"]["periods"]
    is_heating_t = sys_data["system"]["timeseries"]["is_heating_t"]

    uids = [u["uid"] for u in coal_units]

    # ─────────────────────────────────────────────────────────────────────────────
    # 1. 定义变量：
    # - 有功出力：P, (num_units*t,), continual
    # - 煤电机组运行状态：u, (num_units*t,), binary
    # - 机组启动状态：y_st, (num_units*t,), binary
    # - 机组停机状态：y_sd, (num_units*t,), binary
    # - 煤电热备用：R_hot, (num_units*t,), continual
    # - 煤电冷备用：R_cold, (num_units*t,), continual
    # ─────────────────────────────────────────────────────────────────────────────
    
    # P: 实际有功出力 (万千瓦) {('西南电厂_#1', 9): Var(P_coal_西南电厂_#1_9)}
    P = model.add_var("P_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    u = model.add_var("u_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_st = model.add_var("y_st_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_sd = model.add_var("y_sd_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    R_hot = model.add_var("R_hot_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0, ub=float('inf'), vtype='C')
    R_cold = model.add_var("R_cold_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    total_cost = 0.0
    
    # ─────────────────────────────────────────────────────────────────────────────
    # 2. 遍历机组构建约束与成本：
    # ─────────────────────────────────────────────────────────────────────────────
    
    for unit in coal_units:
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        ts = unit["timeseries"]
        maintenance_t = ts["maintenance_t"]

        # 提取参数（直接索引：缺失/非法由 validator._check_coal 拦截，此处不兜底）
        ramp_up = st["ramp_up_wan_kw_per_h"]
        ramp_down = st["ramp_down_wan_kw_per_h"]
        start_up_delta = st["start_up_wan_kw_per_h"] # 启动功率变化量
        shutdown_delta = st["shutdown_down_wan_kw_per_h"] # 停机功率变化量
        min_up_h = st["min_up_h"]
        min_down_h = st["min_down_h"]
        startup_cost = st["startup_cost_wan_yuan"]
        shutdown_cost = st["shutdown_cost_wan_yuan"]
        
        # 燃料成本系数
        fuel_a = st["fuel_a"]
        fuel_b = st["fuel_b"]
        fuel_c = st["fuel_c"]
        fuel_price = st["fuel_price_delivered_wan_yuan_t"] # 标煤到厂价，万元/吨
        
        # 单位标煤综合排放成本（元/吨标煤）：因子按吨标煤计，kg因子×元/kg 与 t因子×元/t 量纲同为 元/吨标煤
        env_yuan_per_t_coal = (
            st["co2_factor_t_per_t_coal"] * st["co2_price_yuan_per_t"]
            + st["so2_factor_kg_per_t_coal"] * st["so2_price_yuan_per_kg"]
            + st["nox_factor_kg_per_t_coal"] * st["nox_price_yuan_per_kg"]
            + st["dust_factor_kg_per_t_coal"] * st["dust_price_yuan_per_kg"]
        )

        fom = st["fom_wan_yuan_per_wan_kw_year"] * p_nom * T / 8760 # Math: 成本1：固定运维成本（全年只计算一次，检修期间依然存在）C^{FOM}{i} = c^{FOM}{i} \cdot P^{cap}_{i}⋅ T / 8760
        total_cost = total_cost + fom
        
        for t in range(T):
            
            # ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
            # 2.1 构建约束：启停、启停互斥、计划检修、出力上下限（考虑供暖期和热备用容量）、向上向下爬坡、最小连续开机停机、冷备用容量
            # 冷、热备用容量下限在系统层中全系统备用总和下限（冷备用率*周最大负荷），机组层只设置备用上限
            # ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
            
            u_prev = u[uid, t-1] if t > 0 else 0.0 # 字典的键取值可以省略元组，u[(uid, t)] 等价于 u[uid, t]，设置 u[uid, -1] = 0
            model.add_constr(u[uid, t] - u_prev == y_st[uid, t] - y_sd[uid, t], name=f"coal_logic_{uid}_{t}") # Math: 约束1：启停逻辑\quad u_{i,t}-u_{i,t-1}=y^{st}_{i,t}-y^{sd}_{i,t}（i 代表机组编号uid，跨分区唯一）
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"coal_mutex_{uid}_{t}") # Math: 约束2：启停互斥 \quad y^{st}_{i,t}+y^{sd}_{i,t}\le1
            model.add_constr(u[uid, t] <= 1 - maintenance_t[t], name=f"coal_maint_{uid}_{t}") # Math: 约束3：计划检修约束\quad u_{i,t}\le1-m_{i,t}（maintenance_t 已经是当前机组的检修计划）

            h = is_heating_t[t]
            P_min = p_nom * (h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]) # Math: 最小出力计算：P^{min}_{i,t}=p_{nom}*(h_{t}⋅P^{min,rate,H}_i+(1-h_t)⋅P^{min,rate,N}_i)（h 表示供暖还是非供暖，H 表示供暖，N表示非供暖，rate表示最小出力率）
            P_max = p_nom * (1 - (h * st["p_max_derate_ratio_heating"] + (1 - h) * st["p_max_derate_ratio_nonheating"])) # Math: 最大出力计算：P^{max}_{i,t}=p_{nom}*(1-(h_t⋅P^{max,derate,H}_i+(1-h_t)⋅P^{max,derate,N}_i))（derate表示受阻率，其余同最小出力计算）
            
            model.add_constr(P[uid, t] >= P_min * u[uid, t], name=f"coal_pmin_{uid}_{t}") # Math: 约束4：出力上下限 (考虑供暖期) \quad P^{min}_{i,t}⋅u_{i,t}\le P_{i,t}\le P^{max}_{i,t}⋅u_{i,t}-R^{hot}_{i,t}
            model.add_constr(P[uid, t] + R_hot[uid, t] <= P_max * u[uid, t], name=f"coal_pmax_{uid}_{t}")

            P_prev = P[uid, t-1] if t > 0 else 0.0 # 首小时爬坡不受限
            model.add_constr(P[uid, t] - P_prev <= ramp_up * u_prev + start_up_delta * y_st[uid, t], name=f"coal_ramp_up_{uid}_{t}") # Math: 约束5：向上爬坡约束（正常运行受爬坡率限制，启动时受启动功率变化率限制）\quad P_{i,t}-P_{i,t-1}\le R^{up}_i⋅ u_{i,t-1}+\Delta^{st}_i⋅ y^{st}_{i,t}（R^{up}_i为向上爬坡率，\Delta^{st}_i为启动功率变化量start\_up\_delta）
            model.add_constr(P_prev - P[uid, t] <= ramp_down * u[uid, t] + shutdown_delta * y_sd[uid, t], name=f"coal_ramp_down_{uid}_{t}") # Math: 约束6：向下爬坡约束（正常运行受爬坡率限制，停机时受停机功率变化率限制）\quad P_{i,t-1}-P_{i,t}\le R^{down}_i\cdot u_{i,t}+\Delta^{sd}_i⋅ y^{sd}_{i,t}（R^{down}_i为向下爬坡率，\Delta^{sd}_i为停机功率变化量shutdown\_delta）

            
            
            model.add_constr(R_cold[uid, t] <= P_max * (1 - u[uid, t]), name=f"coal_cold_off_{uid}_{t}") # Math: 煤电冷备用停机上限约束\quad R^{cold}_{i,t}\le P^{max}_{i}⋅ (1-u_{i,t})
            model.add_constr(R_cold[uid, t] <= P_max * (1 - maintenance_t[t]), name=f"coal_cold_maint_{uid}_{t}") # Math: 煤电冷备用非检修机组上限约束\quad R^{cold}_{i,t}\le P^{max}_i(1-m_{i,t})
            # ─────────────────────────────────────────────────────────────────────────────
            # 2.2 目标成本累加：固定运维、燃料、启停、排放
            # ─────────────────────────────────────────────────────────────────────────────

            coal_rate_t = (fuel_a * (P[uid, t] * P[uid, t]) + fuel_b * P[uid, t] + fuel_c * u[uid, t]) * 1e4 # Math: 成本2***：燃料成本 \quad C^{fuel}_{i,t}=\left(a_i P_{i,t}^2+b_i P_{i,t}+c_i u_{i,t}\right)\times 10^4\times \pi_i（a/b/c 为燃料消耗特性曲线系数，万吨标煤/h；\pi 为标煤到厂价，万元/吨。Word 原文为独立成本二次系数，JSON 未提供，改由消耗×单价实现）
            fuel_cost_t = coal_rate_t * fuel_price
            ss_cost =  startup_cost * y_st[uid, t] + shutdown_cost * y_sd[uid, t] # Math: 成本3：启停成本\quad C^{st}_i⋅ y^{st}_{i,t}+C^{sd}_i⋅ y^{sd}_{i,t}
            env_cost_t = coal_rate_t * env_yuan_per_t_coal / 1e4 # Math: 成本4***：排放成本\quad C^{env}_{i}=\Delta t\sum_{t} B_{i,t}\left(\beta^{CO2}_i p^{CO2}+\beta^{SO2}_i p^{SO2}+\beta^{NOx}_i p^{NOx}+\beta^{dust}_i p^{dust}\right)/10^4 \quad（B 为燃料消耗速率 吨标煤/h；β 为排放因子，每吨标煤；p 为单价。Word：CO2 经节点权重、SO2/NOx/烟尘直接乘 B，本模型 QP 保留二次，统一为 β·B(P)；÷1e4 折万元）

            total_cost = total_cost + fuel_cost_t + ss_cost + env_cost_t

        for t in range(T):
            if t + min_up_h <= T:
                sum_u = 0.0
                for tau in range(t, t + min_up_h):
                    sum_u = sum_u + u[uid, tau]
                model.add_constr(sum_u >= min_up_h * y_st[uid, t], name=f"coal_min_up_{uid}_{t}") # Math: 约束7：最小连续开机时间 \quad \sum_{\tau=t}^{t+T^{up}_i-1} u_{i,\tau} \ge T^{up}_i \cdot y^{st}_{i,t}（T^{up}_i 为最小连续开机小时数 min\_up\_h；t 时刻启动则 [t, t+T^{up}_i-1] 内 u 全为 1。Word 字面指标为 y^{st}_{i,t-1}，按 DECISIONS 维持现状口径；窗口超出周期 t+T^{up}_i>T 时不加）
            if t + min_down_h <= T:
                sum_1_minus_u = 0.0
                for tau in range(t, t + min_down_h):
                    sum_1_minus_u = sum_1_minus_u + (1 - u[uid, tau])
                model.add_constr(sum_1_minus_u >= min_down_h * y_sd[uid, t], name=f"coal_min_down_{uid}_{t}") # Math: 约束8：最小连续停机时间 \quad \sum_{\tau=t}^{t+T^{down}_i-1} (1-u_{i,\tau}) \ge T^{down}_i \cdot y^{sd}_{i,t}（T^{down}_i 为最小连续停机小时数 min\_down\_h；其余同约束7）

    return total_cost
