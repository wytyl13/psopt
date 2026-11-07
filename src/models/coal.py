#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:57
@Author  : niyilong and weiyutao
@File    : coal.py

煤电模块：机组级出力、启停、内部检修决策、备用容量与成本建模。

大类：
- 决策变量：出力 P、运行/启/停状态 u/y_st/y_sd、热冷备用 R_hot/R_cold、
  检修状态 m 与检修开工标志 v_mt（唯一真决策）
- 约束族：启停逻辑与互斥、检修开工窗口与供暖期配合、出力上下限、
  爬坡、最小连续启停、冷备用上限
- 成本段：固定运维、燃料（二次）、启停、排放

对应文档：
- Word《全部模型汇总-1106(5)》2.1 常规电源经济运行模型 → 煤电运行模型；
  检修开工优化口径另见第 1 章 火电检修计划安排模型
- MATLAB doc/matlab/synergy_hainan_30_quick.m：1.3 煤电输入 L132–275、
  2.1 决策变量 L865–896、3.1 煤电约束 L1025–1100、4.1 煤电成本 L1506–1516
  
细节参考：doc\煤电输入三方对照.md
"""

import math

from ..core.model import Model
from ..core.expr import Expr

def build_coal(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建煤电约束与成本，返回成本表达式。

    只处理单个分区，多个分区时 uid 须跨分区唯一（变量键 (uid, t) 不带分区）。

    煤电检修优化：本窗口至多一次连续检修（年度一次由求解策略模块锁死）、
    连续 L 小时（由 maintenance_day 计算得到）、在可行窗口内开工（供暖机组
    在供暖期不能检修）；本质上优化器只对开工时点优化，真实工期不随仿真周期折算。

    滑动窗口求解需跨窗口传递状态的变量（解后窗前把已采信时段的值固定住）：
    v_mt_coal、u_coal、y_st_coal、y_sd_coal。

    Args:
        model (Model): 代数建模容器。
        zone_data (dict): 单个分区 Zone 的数据字典。
        sys_data (dict): 系统级元数据（求解时段数、供暖期标记）。

    Returns:
        Expr: 煤电成本表达式（固定运维 + 燃料 + 启停 + 排放）。
    """
    
    # ────────────────────────────────────────────────────────────────────────────────────────────────────────
    # 1. 输入数据：煤电检修天数 maintenance_day（煤电检修依靠输入检修天数在内部进行决策变量优化）、
    #   煤电、气电、生物质输入供暖机组标志（ heating_unit=1 时该机组供暖期必须开机）
    # - 机组数据：coal_units 机组配置信息 (num_units,), [{"uid": "", "p_nom_wan_kw": "", "static": {}}, {}, ...]
    # - 求解时段：T 标量
    # - 供暖期状态：is_heating_t binary (8760,)
    # - 机组uid列表：uids str (num_units,)
    # ────────────────────────────────────────────────────────────────────────────────────────────────────────
    
    coal_units = zone_data.get("coal", {}).get("units", [])
    if not coal_units:
        return 0.0

    T = sys_data["system"]["periods"]
    is_heating_t = sys_data["system"]["timeseries"]["is_heating_t"]

    uids = [u["uid"] for u in coal_units]

    # ─────────────────────────────────────────────────────────────────────────────
    # 2. 定义变量：
    # - 有功出力：P, (num_units*t,), continual
    # - 煤电机组运行状态：u, (num_units*t,), binary
    # - 机组启动状态：y_st, (num_units*t,), binary
    # - 机组停机状态：y_sd, (num_units*t,), binary
    # - 煤电热备用：R_hot, (num_units*t,), continual
    # - 煤电冷备用：R_cold, (num_units*t,), continual
    # - 检修状态：m_coal, (num_units*t,), continual [0,1]（由 v 求和结构定整）
    # - 检修开工标志：v_mt_coal, (num_units*t,), binary（唯一真决策，全年至多一个1）
    # ─────────────────────────────────────────────────────────────────────────────

    P = model.add_var("P_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # P: 实际有功出力 (万千瓦) {('西南电厂_#1', 9): Var(P_coal_西南电厂_#1_9)}
    u = model.add_var("u_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_st = model.add_var("y_st_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    y_sd = model.add_var("y_sd_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    R_hot = model.add_var("R_hot_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0, ub=float('inf'), vtype='C')
    R_cold = model.add_var("R_cold_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    m_coal = model.add_var("m_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='C') # 检修状态m由v决定，v是二值变量，且全年只能有一个时刻为1，所以m即便是连续变量其最终也是二值形式
    v_mt_coal = model.add_var("v_mt_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B') # 检修开工标志：1=本小时开始检修（唯一真决策，全年至多一个 1）

    total_cost = 0.0
    
    annual = min(8760, len(is_heating_t)) # 年度供暖前缀和（供暖机组检修开工集合判定用）
    prefix = [0] # 前面n小时里的供暖小时总数
    for h in is_heating_t[:annual]:
        prefix.append(prefix[-1] + h)
    
    # ─────────────────────────────────
    # 3. 遍历机组获取输入、构建约束与成本：
    # ─────────────────────────────────
    
    for unit in coal_units:
        
        # ── 3.1 获取输入：──
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        

        # 提取参数（直接索引：缺失/非法由 validator._check_coal 拦截，此处不兜底）
        ramp_up = st["ramp_up_wan_kw_per_h"]
        ramp_down = st["ramp_down_wan_kw_per_h"]
        # start_up_delta = st["start_up_wan_kw_per_h"] # 启动功率变化量（大M爬坡后不进煤电约束，仅光热使用）
        # shutdown_delta = st["shutdown_down_wan_kw_per_h"] # 停机功率变化量（同上）
        min_up_h = st["min_up_h"]
        min_down_h = st["min_down_h"]
        startup_cost = st["startup_cost_wan_yuan"]
        shutdown_cost = st["shutdown_cost_wan_yuan"]
        heating_unit = st["heating_unit"] # 供暖期机组标志
        maintenance_day = st["maintenance_day"] # 检修天数
        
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


        # ── 3.2 构建年度固定运维成本：──
        fom = st["fom_wan_yuan_per_wan_kw_year"] * p_nom * T / 8760 # Math: 成本1：固定运维成本（全年只计算一次，检修期间依然存在）C^{FOM}{i} = c^{FOM}{i} \cdot P^{cap}_{i}⋅ T / 8760
        total_cost = total_cost + fom
        
        
        # ── 3.3 构建检修开工掩码 ──
        L = math.ceil(24 * maintenance_day) # 检修工期折时段数（Δt=1h，ceil 不截短）
        if L > 0:
            # 年度可行开工集合：块 [s, s+L) 须在年内；供暖机组须整块避开采暖期
            allowed = [s for s in range(annual - L + 1)
                       if not heating_unit or prefix[s + L] - prefix[s] == 0] # 如果往后L小时里供暖小时数等于0或者是非供暖机组，记录当前小时为可检修开工机组
            if not allowed:
                raise ValueError(f"煤电 {uid} 检修工期 {L}h 无法在年度内避开供暖期安排")
            allowed_set = set(allowed)
            window_mask = [1 if t in allowed_set else 0 for t in range(T)] # 窗口掩码
        
        for t in range(T):

            # ── 3.4 构建时序约束：启停、启停互斥、计划检修、出力上下限（考虑供暖期和热备用容量）、向上向下爬坡、最小连续开机停机、冷备用容量 ──
            # ── 冷、热备用容量下限在系统层中全系统备用总和下限（冷备用率*周最大负荷），机组层只设置备用上限 ──
            u_prev = u[uid, t-1] if t > 0 else 0.0 # 字典的键取值可以省略元组，u[(uid, t)] 等价于 u[uid, t]，设置 u[uid, -1] = 0
            model.add_constr(u[uid, t] - u_prev == y_st[uid, t] - y_sd[uid, t], name=f"coal_logic_{uid}_{t}") # Math: 约束1：启停逻辑\quad u_{i,t}-u_{i,t-1}=y^{st}_{i,t}-y^{sd}_{i,t}（i 代表机组编号uid，跨分区唯一）
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"coal_mutex_{uid}_{t}") # Math: 约束2：启停互斥 \quad y^{st}_{i,t}+y^{sd}_{i,t}\le1


            if L > 0:
                mt_sum = 0.0 # 从当前时刻 t 开始看过去 L 小时内有没有开工
                for tau in range(max(0, t - L + 1), t + 1):
                    mt_sum = mt_sum + v_mt_coal[uid, tau]
                model.add_constr(m_coal[uid, t] == mt_sum, name=f"coal_m_def_{uid}_{t}") # Math: 约束3.1***：检修状态定义\quad m_{i,t}=\sum_{\tau=\max(0,t-L_i+1)}^{t} v^{mt}_{i,\tau}（t 在检修 ⇔ 过去 L 小时内开工过；开工后连续 L 个时段为 1，所有m无自由度，由v决定；）
                model.add_constr(v_mt_coal[uid, t] <= window_mask[t], name=f"coal_mt_allow_{uid}_{t}") # Math: 约束3.2：检修开工窗口限制\quad v^{mt}_{i,t}\le mask_{i,t}（供暖机组整块避开采暖期，mask是考虑供暖期之后的全周期的检修开工状态掩码）
                model.add_constr(u[uid, t] <= 1 - m_coal[uid, t], name=f"coal_maint_{uid}_{t}") # Math: 约束3.3：检修约束\quad u_{i,t}\le1-m_{i,t}（m 为决策变量，开工时点由模型优化）
                if heating_unit and is_heating_t[t]:
                    model.add_constr(m_coal[uid, t] <= 0, name=f"coal_heat_nomaint_{uid}_{t}") # Math: 约束3.4：供暖期禁检修\quad m_{i,t}\le 0
            
            if heating_unit and is_heating_t[t]:
                model.add_constr(u[uid, t] >= 1, name=f"coal_heat_run_{uid}_{t}") # Math: 约束3.5：供暖期强制开机\quad u_{i,t}\ge 1（heating_unit=1 且供暖期 t 须开机）


            h = is_heating_t[t]
            P_min = p_nom * (h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]) # Math: 最小出力计算：P^{min}_{i,t}=p_{nom}*(h_{t}⋅P^{min,rate,H}_i+(1-h_t)⋅P^{min,rate,N}_i)（h 表示供暖还是非供暖，H 表示供暖，N表示非供暖，rate表示最小出力率）
            P_max = p_nom * (1 - (h * st["p_max_derate_ratio_heating"] + (1 - h) * st["p_max_derate_ratio_nonheating"])) # Math: 最大出力计算：P^{max}_{i,t}=p_{nom}*(1-(h_t⋅P^{max,derate,H}_i+(1-h_t)⋅P^{max,derate,N}_i))（derate表示受阻率，其余同最小出力计算）
            
            model.add_constr(P[uid, t] >= P_min * u[uid, t], name=f"coal_pmin_{uid}_{t}") # Math: 约束4：出力上下限 (考虑供暖期) \quad P^{min}_{i,t}⋅u_{i,t}\le P_{i,t}\le P^{max}_{i,t}⋅u_{i,t}-R^{hot}_{i,t}
            model.add_constr(P[uid, t] + R_hot[uid, t] <= P_max * u[uid, t], name=f"coal_pmax_{uid}_{t}")

            P_prev = P[uid, t-1] if t > 0 else 0.0 # 首小时爬坡不受限
            # model.add_constr(P[uid, t] - P_prev <= ramp_up * u_prev + start_up_delta * y_st[uid, t], name=f"coal_ramp_up_{uid}_{t}") # Math: 约束5：向上爬坡约束（正常运行受爬坡率限制，启动时受启动功率变化率限制）\quad P_{i,t}-P_{i,t-1}\le R^{up}_i⋅ u_{i,t-1}+\Delta^{st}_i⋅ y^{st}_{i,t}（R^{up}_i为向上爬坡率，\Delta^{st}_i为启动功率变化量start\_up_delta）——已废弃：MATLAB 11-07 删启停有效不等式，改大 M
            # model.add_constr(P_prev - P[uid, t] <= ramp_down * u[uid, t] + shutdown_delta * y_sd[uid, t], name=f"coal_ramp_down_{uid}_{t}") # Math: 约束6：向下爬坡约束（正常运行受爬坡率限制，停机时受停机功率变化率限制）\quad P_{i,t-1}-P_{i,t}\le R^{down}_i\cdot u_{i,t}+\Delta^{sd}_i⋅ y^{sd}_{i,t}（R^{down}_i为向下爬坡率，\Delta^{sd}_i为停机功率变化量shutdown\_delta）——已废弃：同上
            model.add_constr(P[uid, t] - P_prev <= ramp_up * u_prev + P_max * (1 - u_prev), name=f"coal_ramp_up_{uid}_{t}") # Math: 约束5：向上爬坡约束（大M形式，停机/刚启动相邻时段不受正常爬坡限制，M 取最大技术出力）\quad P_{i,t}-P_{i,t-1}\le R^{up}_i\cdot u_{i,t-1}+M_i\cdot(1-u_{i,t-1})（R^{up}_i为向上爬坡率，M_i=P^{max}_{i,t}最大技术出力；Word 1.2.1.1(4) 公式图，MATLAB 11-07 大M口径）
            model.add_constr(P_prev - P[uid, t] <= ramp_down * u[uid, t] + P_max * (1 - u[uid, t]), name=f"coal_ramp_down_{uid}_{t}") # Math: 约束6：向下爬坡约束（大M形式，停机/刚启动相邻时段不受正常爬坡限制，M 取最大技术出力）\quad P_{i,t-1}-P_{i,t}\le R^{down}_i\cdot u_{i,t}+M_i\cdot(1-u_{i,t})（R^{down}_i为向下爬坡率，M_i=P^{max}_{i,t}；大M后启停时段不再有SU/SD限制，原启停有效不等式已删）


            model.add_constr(R_cold[uid, t] <= P_max * (1 - u[uid, t]), name=f"coal_cold_off_{uid}_{t}") # Math: 约束7：煤电冷备用停机上限约束\quad R^{cold}_{i,t}\le P^{max}_{i}⋅ (1-u_{i,t})
            if L > 0:
                model.add_constr(R_cold[uid, t] <= P_max * (1 - m_coal[uid, t]), name=f"coal_cold_maint_{uid}_{t}") # Math: 约束8：煤电冷备用非检修机组上限约束\quad R^{cold}_{i,t}\le P^{max}_i(1-m_{i,t})（m 为决策变量）


            # ── 3.5 构建时序目标成本累加：固定运维、燃料、启停、排放 ──
            coal_rate_t = (fuel_a * (P[uid, t] * P[uid, t]) + fuel_b * P[uid, t] + fuel_c * u[uid, t]) * 1e4 # Math: 成本2***：燃料成本 \quad C^{fuel}_{i,t}=\left(a_i P_{i,t}^2+b_i P_{i,t}+c_i u_{i,t}\right)\times 10^4\times \pi_i（a/b/c 为燃料消耗特性曲线系数，万吨标煤/h；\pi 为标煤到厂价，万元/吨。Word 原文为独立成本二次系数，JSON 未提供，改由消耗×单价实现）
            fuel_cost_t = coal_rate_t * fuel_price
            ss_cost =  startup_cost * y_st[uid, t] + shutdown_cost * y_sd[uid, t] # Math: 成本3：启停成本\quad C^{st}_i⋅ y^{st}_{i,t}+C^{sd}_i⋅ y^{sd}_{i,t}
            env_cost_t = coal_rate_t * env_yuan_per_t_coal / 1e4 # Math: 成本4***：排放成本\quad C^{env}_{i}=\Delta t\sum_{t} B_{i,t}\left(\beta^{CO2}_i p^{CO2}+\beta^{SO2}_i p^{SO2}+\beta^{NOx}_i p^{NOx}+\beta^{dust}_i p^{dust}\right)/10^4 \quad（B 为燃料消耗速率 吨标煤/h；β 为排放因子，每吨标煤；p 为单价。Word：CO2 经节点权重、SO2/NOx/烟尘直接乘 B，本模型 QP 保留二次，统一为 β·B(P)；÷1e4 折万元）

            total_cost = total_cost + fuel_cost_t + ss_cost + env_cost_t


        # ── 3.6 构建年度约束：年内恰好一次约束仅在最后一次检修落在当前求解周期内的时候构建 ──
        if L > 0 and allowed[-1] < T:
            mt_total = 0.0
            for tau in range(T):
                mt_total = mt_total + v_mt_coal[uid, tau]
            model.add_constr(mt_total == 1, name=f"coal_mt_once_{uid}") # Math: 约束9***：年内恰好一次连续检修（maintenance_day>0 即今年轮到，必须修）\quad \sum_{t} v^{mt}_{i,t}=1；
        
        for t in range(T):
            if t + min_up_h <= T:
                sum_u = 0.0
                for tau in range(t, t + min_up_h):
                    sum_u = sum_u + u[uid, tau]
                model.add_constr(sum_u >= min_up_h * y_st[uid, t], name=f"coal_min_up_{uid}_{t}") # Math: 约束10：最小连续开机时间 \quad \sum_{\tau=t}^{t+T^{up}_i-1} u_{i,\tau} \ge T^{up}_i \cdot y^{st}_{i,t}（T^{up}_i 为最小连续开机小时数 min\_up\_h；t 时刻启动则 [t, t+T^{up}_i-1] 内 u 全为 1。Word 字面指标为 y^{st}_{i,t-1}，按 DECISIONS 维持现状口径；窗口超出周期 t+T^{up}_i>T 时不加）
            if t + min_down_h <= T:
                sum_1_minus_u = 0.0
                for tau in range(t, t + min_down_h):
                    sum_1_minus_u = sum_1_minus_u + (1 - u[uid, tau])
                model.add_constr(sum_1_minus_u >= min_down_h * y_sd[uid, t], name=f"coal_min_down_{uid}_{t}") # Math: 约束11：最小连续停机时间 \quad \sum_{\tau=t}^{t+T^{down}_i-1} (1-u_{i,\tau}) \ge T^{down}_i \cdot y^{sd}_{i,t}（T^{down}_i 为最小连续停机小时数 min\_down\_h；其余同约束10）

    return total_cost
