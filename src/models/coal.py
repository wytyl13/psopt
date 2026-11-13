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
- 成本段：固定运维、燃料（A′ 分段线性）、启停、排放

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
    # - 机组启动状态：y_st, (num_units*t,), continual [0,1]（本性二值，最优解自动取整，见定义处注释）
    # - 机组停机状态：y_sd, (num_units*t,), continual [0,1]（同上）
    # - 煤电热备用：R_hot, (num_units*t,), continual
    # - 煤电冷备用：R_cold, (num_units*t,), continual
    # - 检修状态：m_coal, (num_units*t,), continual [0,1]（由 v 求和结构定整）
    # - 检修开工标志：v_mt_coal, (num_units*t,), binary（唯一真决策，全年至多一个1）
    # ─────────────────────────────────────────────────────────────────────────────

    P = model.add_var("P_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # P: 实际有功出力 (万千瓦) {('西南电厂_#1', 9): Var(P_coal_西南电厂_#1_9)}
    u = model.add_var("u_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    # 启停指示为什么本性二值却声明为连续（MATLAB trunc 脚本 L866-871 同口径，省 12×2×8760 个二元）：
    # u 是二值，启停逻辑等式 Δu=y_st−y_sd 与 [0,1] 边界一起把开停时刻钉死——启动(Δu=1)时
    # y_st=1+y_sd≥1 而 y_st≤1，只能 y_st=1,y_sd=0；停机(Δu=−1)对称钉死 y_sd=1,y_st=0。
    # 唯一有自由度的是 u 不动的时段（y_st=y_sd=y∈[0,0.5]），但 y>0 在全部用法里只有两种效果：
    # 更贵（启停成本 c·y，c≥0）、更紧（最小启停右端 T·y、互斥 y_st+y_sd≤1），没有一处放松约束，
    # 所以最优解必取 0，全程 0/1，可行域与最优值同二元版完全一致，分支只在 u 上。
    # 等价性前提是启停成本非负，负值由下方守卫报错拦截。
    y_st = model.add_var("y_st_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='C')
    y_sd = model.add_var("y_sd_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='C')
    R_hot = model.add_var("R_hot_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0, ub=float('inf'), vtype='C')
    R_cold = model.add_var("R_cold_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    m_coal = model.add_var("m_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='C') # 检修状态m由v决定，v是二值变量，且全年只能有一个时刻为1，所以m即便是连续变量其最终也是二值形式
    v_mt_coal = model.add_var("v_mt_coal", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B') # 检修开工标志：1=本小时开始检修（唯一真决策，全年至多一个 1）
    MT_count = model.add_var("MT_count_coal", index_set=[(uid, k) for uid in uids for k in range(T + 1)], lb=0.0, ub=1.0, vtype='C') # 累计开工次数 MT_count[uid,k]=Σ_{τ<k} v_mt（MATLAB MT_th_count 同构，L866/L1011-1012）：连续即可，整性由二进制 v_mt 递推传递；供 m_def 差分用

    # 周期前初态（决策变量）：连续即可——t=0 启停逻辑等式 u[0]-u_init=y_st-y_sd 右边∈{-1,0,1} 传递整性；不进 strategy 二进制组
    u_init = model.add_var("u_init_coal", index_set=uids, lb=0.0, ub=1.0, vtype='C') # 周期前运行状态
    P_init = model.add_var("P_init_coal", index_set=uids, lb=0.0, ub=float('inf'), vtype='C') # 周期前出力，万kW

    total_cost = 0.0
    coal_rate = {} # 折线煤耗表达式（吨标煤/h，键 (uid,t)）：system.py 碳帽煤电段取用（×co2_factor_t_per_t_coal 即 CO₂，MATLAB CO2_th 同口径）
    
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
        if startup_cost < 0 or shutdown_cost < 0: # y_st/y_sd 连续化等价性依赖成本非负（见变量定义处注释）
            raise ValueError(f"{uid}: 启停成本为负（st={startup_cost}, sd={shutdown_cost}），y_st/y_sd 须改回二元，人工裁决")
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


        # ─────────────────────────────────
        # 3.11 煤耗二次曲线与分段线性化：ax^2+bx+c
        # ─────────────────────────────────
        # 3.11.1 凸性检查：
        if fuel_a <= 0:
            raise ValueError(f"煤电 {uid} fuel_a={fuel_a} ≤ 0：曲线非凸，分段线性化前提不成立")
        
        # 3.11.2 折线预计算：出力区间取供暖/非供暖两态包络（机组级固定，不逐小时重建），等分 5 段
        p_lo = p_nom * min(st["p_min_ratio_heating"], st["p_min_ratio_nonheating"])
        p_hi = p_nom * (1 - min(st["p_max_derate_ratio_heating"], st["p_max_derate_ratio_nonheating"]))
        dP = (p_hi - p_lo) / 5.0
        if dP <= 0:
            raise ValueError(f"煤电 {uid} 出力区间退化：p_lo={p_lo}, p_hi={p_hi}")
        node_p = [p_lo + dP * k for k in range(6)]                                # 6 节点出力，万kW
        node_b = [fuel_a * p * p + fuel_b * p + fuel_c for p in node_p]           # 节点煤耗，万吨标煤/h
        seg_slope = [(node_b[k + 1] - node_b[k]) / dP for k in range(5)]          # 段价=弦斜率，万吨标煤/(h·万kW)
        
        # 3.11.3 δ 变量：第 k 段出力用量（0 ≤ δ_k ≤ 段宽），与 P 一起被求解；连续变量，不进 strategy 二进制组
        delta = model.add_var(
            f"delta_coal_{uid}",
            index_set=[(uid, k, t) for k in range(5) for t in range(T)],
            lb=0.0, ub=dP, vtype='C'
        )


        # ── 3.11.4 初态边界（t=0 供暖态对应的出力区间）：初态为决策变量，须约束在合法出力区间内 ──
        h0 = is_heating_t[0]
        P_min0 = p_nom * (h0 * st["p_min_ratio_heating"] + (1 - h0) * st["p_min_ratio_nonheating"])
        P_max0 = p_nom * (1 - (h0 * st["p_max_derate_ratio_heating"] + (1 - h0) * st["p_max_derate_ratio_nonheating"]))
        model.add_constr(P_init[(uid,)] >= P_min0 * u_init[(uid,)], name=f"coal_init_pmin_{uid}") # Math: 初态下限 \quad P^{init}_{i}\ge P^{min}_{i,0}\cdot u^{init}_{i}
        model.add_constr(P_init[(uid,)] <= P_max0 * u_init[(uid,)], name=f"coal_init_pmax_{uid}") # Math: 初态上限 \quad P^{init}_{i}\le P^{max}_{i,0}\cdot u^{init}_{i}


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

            # 约束3.0：累计开工次数递推（MATLAB L1011-1012 MT_th_count 同构）
            model.add_constr(MT_count[uid, 0] == 0, name=f"coal_mt_cnt0_{uid}") # Math: 约束3.0a：累计初值 \quad MT\_count_{i,0}=0
            for t in range(T):
                model.add_constr(MT_count[uid, t + 1] - MT_count[uid, t] == v_mt_coal[uid, t], name=f"coal_mt_cnt_{uid}_{t}") # Math: 约束3.0b：累计递推 \quad MT\_count_{i,t+1}-MT\_count_{i,t}=v^{mt}_{i,t}（每行 3 个非零元）

        for t in range(T):

            # ── 3.4 构建时序约束：启停、启停互斥、计划检修、出力上下限（考虑供暖期和热备用容量）、向上向下爬坡、最小连续开机停机、冷备用容量 ──
            # ── 冷、热备用容量下限在系统层中全系统备用总和下限（冷备用率*周最大负荷），机组层只设置备用上限 ──

            # 初始状态停机状态变为决策变量、把出力定位连续变量
            # u_prev = u[uid, t-1] if t > 0 else 0.0 # 原固定停机初态（DECISIONS 2026-11-04，已被决策变量取代）
            u_prev = u[uid, t-1] if t > 0 else u_init[(uid,)] # 字典的键取值可以省略元组，u[(uid, t)] 等价于 u[uid, t]；周期前取初态决策变量 u_init
            model.add_constr(u[uid, t] - u_prev == y_st[uid, t] - y_sd[uid, t], name=f"coal_logic_{uid}_{t}") # Math: 约束1：启停逻辑\quad u_{i,t}-u_{i,t-1}=y^{st}_{i,t}-y^{sd}_{i,t}（i 代表机组编号uid，跨分区唯一）
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"coal_mutex_{uid}_{t}") # Math: 约束2：启停互斥 \quad y^{st}_{i,t}+y^{sd}_{i,t}\le1


            if L > 0:
                model.add_constr(m_coal[uid, t] == MT_count[uid, t + 1] - MT_count[uid, max(0, t - L + 1)], name=f"coal_m_def_{uid}_{t}") # Math: 约束3.1***：检修状态定义（累计差分式，MATLAB L1022 同构）\quad m_{i,t}=MT\_count_{i,t+1}-MT\_count_{i,\max(0,t-L_i+1)}（与原滑窗和 m_{i,t}=\sum_{\tau=\max(0,t-L_i+1)}^{t} v^{mt}_{i,\tau} 数学等价：t 在检修 ⇔ 过去 L 小时内开工过；每行 ≤3 个非零元。改写动机：原稠密和式单族非零元约 4000 万，占 8760 全模型 78%，求解器内存爆，见 DECISIONS 2026-11-11）
                model.add_constr(v_mt_coal[uid, t] <= window_mask[t], name=f"coal_mt_allow_{uid}_{t}") # Math: 约束3.2：检修开工窗口限制\quad v^{mt}_{i,t}\le mask_{i,t}（供暖机组整块避开采暖期，mask是考虑供暖期之后的全周期的检修开工状态掩码）
                model.add_constr(u[uid, t] <= 1 - m_coal[uid, t], name=f"coal_maint_{uid}_{t}") # Math: 约束3.3：检修约束\quad u_{i,t}\le1-m_{i,t}（m 为决策变量，开工时点由模型优化）
                if heating_unit and is_heating_t[t]:
                    model.add_constr(m_coal[uid, t] <= 0, name=f"coal_heat_nomaint_{uid}_{t}") # Math: 约束3.4（核对为强等于0）：供暖期禁检修\quad m_{i,t}\le 0


            if heating_unit and is_heating_t[t]:
                model.add_constr(u[uid, t] >= 1, name=f"coal_heat_run_{uid}_{t}") # Math: 约束3.5：供暖期强制开机\quad u_{i,t}\ge 1（heating_unit=1 且供暖期 t 须开机）


            h = is_heating_t[t]
            P_min = p_nom * (h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]) # Math: 最小出力计算：P^{min}_{i,t}=p_{nom}*(h_{t}⋅P^{min,rate,H}_i+(1-h_t)⋅P^{min,rate,N}_i)（h 表示供暖还是非供暖，H 表示供暖，N表示非供暖，rate表示最小出力率）
            P_max = p_nom * (1 - (h * st["p_max_derate_ratio_heating"] + (1 - h) * st["p_max_derate_ratio_nonheating"])) # Math: 最大出力计算：P^{max}_{i,t}=p_{nom}*(1-(h_t⋅P^{max,derate,H}_i+(1-h_t)⋅P^{max,derate,N}_i))（derate表示受阻率，其余同最小出力计算）
            
            model.add_constr(P[uid, t] >= P_min * u[uid, t], name=f"coal_pmin_{uid}_{t}") # Math: 约束4：出力上下限 (考虑供暖期、热备用) \quad P^{min}_{i,t}⋅u_{i,t}\le P_{i,t}\le P^{max}_{i,t}⋅u_{i,t}-R^{hot}_{i,t}
            model.add_constr(P[uid, t] + R_hot[uid, t] <= P_max * u[uid, t], name=f"coal_pmax_{uid}_{t}")
            model.add_constr(P[uid, t] == node_p[0] * u[uid, t] + sum(delta[uid, k, t] for k in range(5)), name=f"coal_pwl_def_{uid}_{t}") # Math: 约束4.1：分段出力定义 \quad P_{i,t}=P^{node0}_{i}\,u_{i,t}+\sum_{k=1}^{5}\delta_{i,k,t}（δ 为各段用量；P 与 δ 一起求解，此式锁死两边防虚报；凸+求最小 ⇒ δ 自动顺序填段，无需 z/SOS2，依据 doc/煤耗二次曲线与分段线性化.md 2.1）

            # P_prev = P[uid, t-1] if t > 0 else 0.0 # 原固定零出力初态（已被决策变量取代）
            P_prev = P[uid, t-1] if t > 0 else P_init[(uid,)] # 周期前取初态决策变量 P_init，t=0 爬坡经大 M 式自然生效
            # model.add_constr(P[uid, t] - P_prev <= ramp_up * u_prev + start_up_delta * y_st[uid, t], name=f"coal_ramp_up_{uid}_{t}") # Math: 约束5：向上爬坡约束（正常运行受爬坡率限制，启动时受启动功率变化率限制）\quad P_{i,t}-P_{i,t-1}\le R^{up}_i⋅ u_{i,t-1}+\Delta^{st}_i⋅ y^{st}_{i,t}（R^{up}_i为向上爬坡率，\Delta^{st}_i为启动功率变化量start\_up_delta）——已废弃：MATLAB 11-07 删启停有效不等式，改大 M
            # model.add_constr(P_prev - P[uid, t] <= ramp_down * u[uid, t] + shutdown_delta * y_sd[uid, t], name=f"coal_ramp_down_{uid}_{t}") # Math: 约束6：向下爬坡约束（正常运行受爬坡率限制，停机时受停机功率变化率限制）\quad P_{i,t-1}-P_{i,t}\le R^{down}_i\cdot u_{i,t}+\Delta^{sd}_i⋅ y^{sd}_{i,t}（R^{down}_i为向下爬坡率，\Delta^{sd}_i为停机功率变化量shutdown\_delta）——已废弃：同上
            model.add_constr(P[uid, t] - P_prev <= ramp_up * u_prev + P_max * (1 - u_prev), name=f"coal_ramp_up_{uid}_{t}") # Math: 约束5：向上爬坡约束（大M形式，停机/刚启动相邻时段不受正常爬坡限制，M 取最大技术出力）\quad P_{i,t}-P_{i,t-1}\le R^{up}_i\cdot u_{i,t-1}+M_i\cdot(1-u_{i,t-1})（R^{up}_i为向上爬坡率，M_i=P^{max}_{i,t}最大技术出力；Word 1.2.1.1(4) 公式图，MATLAB 11-07 大M口径）
            model.add_constr(P_prev - P[uid, t] <= ramp_down * u[uid, t] + P_max * (1 - u[uid, t]), name=f"coal_ramp_down_{uid}_{t}") # Math: 约束6：向下爬坡约束（大M形式，停机/刚启动相邻时段不受正常爬坡限制，M 取最大技术出力）\quad P_{i,t-1}-P_{i,t}\le R^{down}_i\cdot u_{i,t}+M_i\cdot(1-u_{i,t})（R^{down}_i为向下爬坡率，M_i=P^{max}_{i,t}；大M后启停时段不再有SU/SD限制，原启停有效不等式已删）


            model.add_constr(R_cold[uid, t] <= P_max * (1 - u[uid, t]), name=f"coal_cold_off_{uid}_{t}") # Math: 约束7：煤电冷备用停机上限约束\quad R^{cold}_{i,t}\le P^{max}_{i}⋅ (1-u_{i,t})
            if L > 0:
                model.add_constr(R_cold[uid, t] <= P_max * (1 - m_coal[uid, t]), name=f"coal_cold_maint_{uid}_{t}") # Math: 约束8：煤电冷备用非检修机组上限约束\quad R^{cold}_{i,t}\le P^{max}_i(1-m_{i,t})（m 为决策变量）


            # ── 3.5 构建时序目标成本累加：固定运维、燃料、启停、排放 ──
            coal_rate_t = (node_b[0] * u[uid, t] + sum(seg_slope[k] * delta[uid, k, t] for k in range(5))) * 1e4 # Math: 成本2***：燃料成本（A′ 分段线性）\quad C^{fuel}_{i,t}=\left(B^{node0}_{i}\,u_{i,t}+\sum_{k} s_{i,k}\,\delta_{i,k,t}\right)\times10^4\times\pi_i（B^{node0} 首节点煤耗、s 段价=弦斜率。Word 用 λ+SOS2、MATLAB 用 δ+z，本模型 δ 无锁：凸(fuel_a>0)+求最小 ⇒ 顺序填段自动成立；原 QP 二次式已删，见 doc/煤耗二次曲线与分段线性化.md）
            # coal_rate_t = (fuel_a * (P[uid, t] * P[uid, t]) + fuel_b * P[uid, t] + fuel_c * u[uid, t]) * 1e4 # Math: 成本2***：燃料成本 \quad C^{fuel}_{i,t}=\left(a_i P_{i,t}^2+b_i P_{i,t}+c_i u_{i,t}\right)\times 10^4\times \pi_i（a/b/c 为燃料消耗特性曲线系数，万吨标煤/h；\pi 为标煤到厂价，万元/吨。Word 原文为独立成本二次系数，JSON 未提供，改由消耗×单价实现）
            coal_rate[uid, t] = coal_rate_t # 供碳帽取用（系统级约束，现在不考虑碳排放上限，可以注释）

            fuel_cost_t = coal_rate_t * fuel_price
            ss_cost =  startup_cost * y_st[uid, t] + shutdown_cost * y_sd[uid, t] # Math: 成本3：启停成本\quad C^{st}_i⋅ y^{st}_{i,t}+C^{sd}_i⋅ y^{sd}_{i,t}
            env_cost_t = coal_rate_t * env_yuan_per_t_coal / 1e4 # Math: 成本4***（元/万千瓦）：排放成本\quad C^{env}_{i}=\Delta t\sum_{t} B_{i,t}\left(\beta^{CO2}_i p^{CO2}+\beta^{SO2}_i p^{SO2}+\beta^{NOx}_i p^{NOx}+\beta^{dust}_i p^{dust}\right)/10^4 \quad（B 为燃料消耗速率 吨标煤/h；β 为排放因子，每吨标煤；p 为单价。Word：CO2 经节点权重、SO2/NOx/烟尘直接乘 B，本模型分段线性，统一为 β·B(P) 折线；÷1e4 折万元）

            total_cost = total_cost + fuel_cost_t + ss_cost + env_cost_t


        # ── 3.6 构建年度约束：年内恰好一次约束仅在最后一次检修落在当前求解周期内的时候构建 ──
        if L > 0 and allowed[-1] < T:
            model.add_constr(MT_count[uid, T] == 1, name=f"coal_mt_once_{uid}") # Math: 约束9***：年内恰好一次连续检修（maintenance_day>0 即今年轮到，必须修；累计式，与原 \sum_{t} v^{mt}_{i,t}=1 等价，单系数代替 8760 项求和）\quad MT\_count_{i,T}=1（触发条件不变：年度最晚可行开工点 allowed[-1] 落入本周期 T 内才强制）
        
        for t in range(T):
            if t + min_up_h <= T:
                sum_u = 0.0
                for tau in range(t, t + min_up_h):
                    sum_u = sum_u + u[uid, tau]
                model.add_constr(sum_u >= min_up_h * y_st[uid, t], name=f"coal_min_up_{uid}_{t}") # Math: 约束10：最小连续开机时间 \quad \sum_{\tau=t}^{t+T^{up}_i-1} u_{i,\tau} \ge T^{up}_i \cdot y^{st}_{i,t}（T^{up}_i 为最小连续开机小时数 min\_up\_h；t 时刻启动则 [t, t+T^{up}_i-1] 内 u 全为 1。Word 字面指标为 y^{st}_{i,t-1}，按 DECISIONS 维持现状口径）
            else:
                sum_u = 0.0
                for tau in range(t, T):
                    sum_u = sum_u + u[uid, tau]
                model.add_constr(sum_u >= (T - t) * y_st[uid, t], name=f"coal_min_up_{uid}_{t}") # Math: 约束10*：最小连续开机时间尾端截断（2026-11-11 同步方案 #5，对齐 MATLAB 回望式：末 T^{up}_i-1 小时内启动须保持开机到周期末）\quad \sum_{\tau=t}^{T-1} u_{i,\tau} \ge (T-t) \cdot y^{st}_{i,t}
            if t + min_down_h <= T:
                sum_1_minus_u = 0.0
                for tau in range(t, t + min_down_h):
                    sum_1_minus_u = sum_1_minus_u + (1 - u[uid, tau])
                model.add_constr(sum_1_minus_u >= min_down_h * y_sd[uid, t], name=f"coal_min_down_{uid}_{t}") # Math: 约束11：最小连续停机时间 \quad \sum_{\tau=t}^{t+T^{down}_i-1} (1-u_{i,\tau}) \ge T^{down}_i \cdot y^{sd}_{i,t}（T^{down}_i 为最小连续停机小时数 min\_down\_h；其余同约束10）
            else:
                sum_1_minus_u = 0.0
                for tau in range(t, T):
                    sum_1_minus_u = sum_1_minus_u + (1 - u[uid, tau])
                model.add_constr(sum_1_minus_u >= (T - t) * y_sd[uid, t], name=f"coal_min_down_{uid}_{t}") # Math: 约束11*：最小连续停机时间尾端截断（同约束10*）\quad \sum_{\tau=t}^{T-1} (1-u_{i,\tau}) \ge (T-t) \cdot y^{sd}_{i,t}
    
    # model._coal_rate = coal_rate # 折线煤耗（吨标煤/h）传给 system.py 碳帽——2026-11-13 注释：唯一读取方 system.py 碳帽死代码已一并注释，恢复碳帽时两处同时取消

    return total_cost
