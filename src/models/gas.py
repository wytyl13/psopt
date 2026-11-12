#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/10
@Author  : niyilong and weiyutao(气电改造：供暖全年必开改读 heating_unit、大M爬坡、初态决策变量、前向窗最小启停、FOM 折算)
@File    : gas.py

气电模块：机组级出力、启停、外生检修、备用容量与成本建模。

大类：
- 决策变量：出力 P、运行/启/停状态 u/y_st/y_sd、热冷备用 R_hot/R_cold、
  周期前初态 u_init/P_init
- 约束族：启停逻辑与互斥、外生计划检修、供热机组全年强制开机、
  出力上下限、大M爬坡、最小连续启停、冷备用上限
- 成本段：固定运维、燃料（线性气耗）、启停、碳排放

对应文档：
- Word《全部模型汇总-1106(5)》气电运行模型：运行约束(1)~(8)（(2) 计划检修为外生
  输入非决策变量；(8) 供热气电机组全年强制运行——全年必开/禁检修/禁停机）、
  气电运行成本(1)~(4)
- MATLAB doc/matlab/synergy_hainan_30_quick.m：1.4 气电输入 L260–310、
  3.2 气电约束 L1088–1127、气电成本 L1501–1506
"""

from ..core.model import Model
from ..core.expr import Expr

def build_gas(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建气电约束与成本，返回成本表达式。

    只处理单个分区，多个分区时 uid 须跨分区唯一（变量键 (uid, t) 不带分区）。

    气电与煤电（coal.py）的差异口径：
    - 检修为外生输入 maintenance_t（Word (2)"已知输入参数，而非优化决策变量"，
      MATLAB m_gas 同为输入；煤电为内部开工决策优化）；
    - heating_unit=1 的供热机组全年强制开机（Word (8)，非煤电的供暖期开机），
      其全年禁检修/禁停机由输入侧保证（供热机组 maintenance_t 全 0）；
    - 燃料成本线性：单位发电气耗 q × 气价（Word 成本(1)；Word/Excel/MATLAB 三方
      均无二次气耗曲线，无折线化对象）。

    滑动窗口求解需跨窗口传递状态的变量（解后窗前把已采信时段的值固定住）：
    u_gas、y_st_gas、y_sd_gas。

    Args:
        model (Model): 代数建模容器。
        zone_data (dict): 单个分区 Zone 的数据字典。
        sys_data (dict): 系统级元数据（求解时段数、供暖期标记）。

    Returns:
        Expr: 气电成本表达式（固定运维 + 燃料 + 启停 + 碳排放）。
    """

    # ─────────────────────────────────────────────────────────────────────────────
    # 1. 输入数据：气电检修曲线 maintenance_t（外生计划检修，1=检修停机）、
    #   供暖机组标志 heating_unit（=1 全年强制开机，供热气电承担工业热负荷）
    # - 机组数据：gas_units 机组配置信息 (num_units,), [{"uid": "", "p_nom_wan_kw": "", "static": {}, "timeseries": {}}, ...]
    # - 求解时段：T 标量（Δt=1h，JSON timestep_h 统一为 1，耗气量/爬坡不再乘时间步长）
    # - 供暖期状态：is_heating_t binary (8760,)（出力上下限两态取值用；全年必开与此无关）
    # - 机组uid列表：uids str (num_units,)
    # ─────────────────────────────────────────────────────────────────────────────

    gas_units = zone_data.get("gas", {}).get("units", [])
    if not gas_units:
        return 0.0

    T = sys_data["system"]["periods"]
    is_heating_t = sys_data["system"]["timeseries"]["is_heating_t"]

    uids = [u["uid"] for u in gas_units]

    # ─────────────────────────────────────────────────────────────────────────────
    # 2. 定义变量：
    # - 有功出力：P, (num_units*t,), continual
    # - 气电机组运行状态：u, (num_units*t,), binary
    # - 机组启动状态：y_st, (num_units*t,), continual [0,1]（本性二值，最优解自动取整，见定义处注释）
    # - 机组停机状态：y_sd, (num_units*t,), continual [0,1]（同上）
    # - 气电热备用：R_hot, (num_units*t,), continual
    # - 气电冷备用：R_cold, (num_units*t,), continual
    # - 周期前初态：u_init / P_init, (num_units,), continual
    # ─────────────────────────────────────────────────────────────────────────────

    P = model.add_var("P_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    u = model.add_var("u_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
    # 启停指示为什么本性二值却声明为连续（MATLAB trunc 脚本 L866-871 同口径，省 19×2×8760 个二元）：
    # u 是二值，启停逻辑等式 Δu=y_st−y_sd 与 [0,1] 边界一起把开停时刻钉死——启动(Δu=1)时
    # y_st=1+y_sd≥1 而 y_st≤1，只能 y_st=1,y_sd=0；停机(Δu=−1)对称钉死 y_sd=1,y_st=0。
    # 唯一有自由度的是 u 不动的时段（y_st=y_sd=y∈[0,0.5]），但 y>0 在全部用法里只有两种效果：
    # 更贵（启停成本 c·y，c≥0）、更紧（最小启停右端 T·y、互斥 y_st+y_sd≤1），没有一处放松约束，
    # 所以最优解必取 0，全程 0/1，可行域与最优值同二元版完全一致，分支只在 u 上。
    # 等价性前提是启停成本非负，负值由下方守卫报错拦截。
    y_st = model.add_var("y_st_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='C')
    y_sd = model.add_var("y_sd_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='C')
    R_hot = model.add_var("R_hot_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    R_cold = model.add_var("R_cold_gas", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

    # 周期前初态（决策变量）：连续即可——t=0 启停逻辑等式 u[0]-u_init=y_st-y_sd 右边∈{-1,0,1} 传递整性；不进 strategy 二进制组
    u_init = model.add_var("u_init_gas", index_set=uids, lb=0.0, ub=1.0, vtype='C') # 周期前运行状态
    P_init = model.add_var("P_init_gas", index_set=uids, lb=0.0, ub=float('inf'), vtype='C') # 周期前出力，万kW

    total_cost = 0.0

    # ─────────────────────────────────
    # 3. 遍历机组获取输入、构建约束与成本：
    # ─────────────────────────────────

    for unit in gas_units:

        # ── 3.1 获取输入：──
        uid = unit["uid"]
        p_nom = unit["p_nom_wan_kw"]
        st = unit["static"]
        ts = unit["timeseries"]

        # 提取参数（直接索引：缺失/非法由 validator._check_gas 拦截，此处不兜底）
        ramp_up = st["ramp_up_wan_kw_per_h"]
        ramp_down = st["ramp_down_wan_kw_per_h"]
        # start_up_delta = st["start_up_wan_kw_per_h"] # 启动功率变化量（大M爬坡后不进气电约束，键保留作资源属性）
        # shutdown_delta = st["shutdown_down_wan_kw_per_h"] # 停机功率变化量（同上）
        min_up_h = st["min_up_h"]
        min_down_h = st["min_down_h"]
        startup_cost = st["startup_cost_wan_yuan"]
        shutdown_cost = st["shutdown_cost_wan_yuan"]
        if startup_cost < 0 or shutdown_cost < 0: # y_st/y_sd 连续化等价性依赖成本非负（见变量定义处注释）
            raise ValueError(f"{uid}: 启停成本为负（st={startup_cost}, sd={shutdown_cost}），y_st/y_sd 须改回二元，人工裁决")
        heating_unit = st["heating_unit"] # 供热机组标志（=1 全年强制开机，区别于煤电的供暖期开机）
        maintenance_t = ts["maintenance_t"] # 外生计划检修曲线（1=检修停机，Word (2)：已知输入非决策变量）
        # mode = st.get("mode") # 已不读（2026-11-10：供暖判定改 heating_unit，mode 键保留作资源属性）

        # 燃料与排放参数（数据字段名保持不变：fuel_cost_wan_yuan_per_wan_kwh 实际含义为
        # 单位发电气耗 q[i]，标立方米/万千瓦时）
        gas_consumption_unit = st["fuel_cost_wan_yuan_per_wan_kwh"]
        gas_price = st["fuel_price_delivered_wan_yuan_per_nm3"]
        co2_factor_power = st["co2_factor_t_per_wan_kwh"]
        co2_price = st["co2_price_yuan_per_t"]
        # γ_gas[i]=γ_power[i]/q[i]：单位天然气排放因子（tCO₂/Nm³），由单位发电排放因子与气耗推导（Word 成本(4)）


        # ── 3.2 初态边界（t=0 供暖态对应的出力区间）：初态为决策变量，须约束在合法出力区间内 ──
        h0 = is_heating_t[0]
        P_min0 = p_nom * (h0 * st["p_min_ratio_heating"] + (1 - h0) * st["p_min_ratio_nonheating"])
        P_max0 = p_nom * (1 - (h0 * st["p_max_derate_ratio_heating"] + (1 - h0) * st["p_max_derate_ratio_nonheating"]))
        model.add_constr(P_init[(uid,)] >= P_min0 * u_init[(uid,)], name=f"gas_init_pmin_{uid}") # Math: 初态下限 \quad P^{init}_{i}\ge P^{min}_{i,0}\cdot u^{init}_{i}
        model.add_constr(P_init[(uid,)] <= P_max0 * u_init[(uid,)], name=f"gas_init_pmax_{uid}") # Math: 初态上限 \quad P^{init}_{i}\le P^{max}_{i,0}\cdot u^{init}_{i}


        # ── 3.3 构建年度固定运维成本：──
        fom = st["fom_wan_yuan_per_wan_kw_year"] * p_nom * T / 8760 # Math: 成本(2)：固定运维成本（按仿真时长折算，检修期间依然存在）\quad C^{FOM}_{i} = c^{FOM}_{i}\cdot P^{cap}_{i}\cdot T/8760（Word 原式无时间项为全年额，折算口径同煤电/MATLAB fixedCostScale）
        total_cost = total_cost + fom # 2026-11-12 补：此前算而未加，目标恒少气电 FOM 段（coal.py 同位置有此行）


        for t in range(T):

            # ── 3.4 构建时序约束：启停、启停互斥、外生计划检修、供热全年必开、出力上下限（考虑供暖期和热备用容量）、向上向下爬坡（大M）、冷备用容量 ──
            # ── 冷、热备用容量下限在系统层中全系统备用总和下限（冷备用率*周最大负荷），机组层只设置备用上限 ──

            # 周期前状态为决策变量（u_init/P_init），t=0 启停逻辑与爬坡经初态变量自然生效
            u_prev = u[uid, t-1] if t > 0 else u_init[(uid,)] # 周期前取初态决策变量 u_init；字典的键取值可以省略元组，u[(uid, t)] 等价于 u[uid, t]
            model.add_constr(u[uid, t] - u_prev == y_st[uid, t] - y_sd[uid, t], name=f"gas_logic_{uid}_{t}") # Math: 约束(1)：启停逻辑\quad u_{i,t}-u_{i,t-1}=y^{st}_{i,t}-y^{sd}_{i,t}（i 代表机组编号uid，跨分区唯一）
            model.add_constr(y_st[uid, t] + y_sd[uid, t] <= 1, name=f"gas_mutex_{uid}_{t}") # Math: 约束(1)：启停互斥 \quad y^{st}_{i,t}+y^{sd}_{i,t}\le1

            # 外生计划检修（区别于煤电：m 为已知输入，非决策变量）
            model.add_constr(u[uid, t] <= 1 - maintenance_t[t], name=f"gas_maint_{uid}_{t}") # Math: 约束(2)：计划检修状态输入约束\quad u_{i,t}\le1-m_{i,t}（m_{i,t}=1 检修必须停机；m_{i,t}=0 是否运行由优化决定）

            # 供热机组全年强制开机（Word (8)-1；煤电为供暖期开机 coal_heat_run）。
            # 全年禁检修/禁停机（Word (8)-2/-3）由输入侧保证：供热机组 maintenance_t 恒 0，u≥1 即排除停机
            if heating_unit:
                model.add_constr(u[uid, t] >= 1, name=f"gas_heat_run_{uid}_{t}") # Math: 约束(8)：供热气电机组全年强制开机\quad u_{i,t}\ge 1,\ \forall t（供热机组承担工业热负荷，不受供暖期/非供暖期划分影响；全年必开不等于全年满负荷，出力下限约束(3)仍在）

            h = is_heating_t[t]
            P_min = p_nom * (h * st["p_min_ratio_heating"] + (1 - h) * st["p_min_ratio_nonheating"]) # Math: 最小出力计算：P^{min}_{i,t}=p_{nom}*(h_{t}⋅P^{min,rate,H}_i+(1-h_t)⋅P^{min,rate,N}_i)（h 表示供暖还是非供暖，H 表示供暖，N表示非供暖，rate表示最小出力率）
            P_max = p_nom * (1 - (h * st["p_max_derate_ratio_heating"] + (1 - h) * st["p_max_derate_ratio_nonheating"])) # Math: 最大出力计算：P^{max}_{i,t}=p_{nom}*(1-(h_t⋅P^{max,derate,H}_i+(1-h_t)⋅P^{max,derate,N}_i))（derate表示受阻率，其余同最小出力计算）

            model.add_constr(P[uid, t] >= P_min * u[uid, t], name=f"gas_pmin_{uid}_{t}") # Math: 约束(3)：出力上下限 (考虑供暖期、热备用) \quad P^{min}_{i,t}⋅u_{i,t}\le P_{i,t}\le P^{max}_{i,t}⋅u_{i,t}-R^{hot}_{i,t}
            model.add_constr(P[uid, t] + R_hot[uid, t] <= P_max * u[uid, t], name=f"gas_pmax_{uid}_{t}")

            P_prev = P[uid, t-1] if t > 0 else P_init[(uid,)] # 周期前取初态决策变量 P_init，t=0 爬坡经大 M 式自然生效
            model.add_constr(P[uid, t] - P_prev <= ramp_up * u_prev + P_max * (1 - u_prev), name=f"gas_ramp_up_{uid}_{t}") # Math: 约束(4)：向上爬坡约束（大M形式，停机/刚启动相邻时段不受正常爬坡限制，M 取最大技术出力）\quad P_{i,t}-P_{i,t-1}\le R^{up}_i\cdot u_{i,t-1}+M_i\cdot(1-u_{i,t-1})（R^{up}_i为向上爬坡率，M_i=P^{max}_{i,t}最大技术出力；Word (4)/MATLAB L1101 大M口径）
            model.add_constr(P_prev - P[uid, t] <= ramp_down * u[uid, t] + P_max * (1 - u[uid, t]), name=f"gas_ramp_down_{uid}_{t}") # Math: 约束(4)：向下爬坡约束（大M形式，停机/刚启动相邻时段不受正常爬坡限制，M 取最大技术出力）\quad P_{i,t-1}-P_{i,t}\le R^{down}_i\cdot u_{i,t}+M_i\cdot(1-u_{i,t})（大M后启停时段不再有SU/SD限制）

            model.add_constr(R_cold[uid, t] <= P_max * (1 - u[uid, t]), name=f"gas_cold_off_{uid}_{t}") # Math: 约束(7)：气电冷备用停机上限约束\quad R^{cold}_{i,t}\le P^{max}_{i}⋅ (1-u_{i,t})
            model.add_constr(R_cold[uid, t] <= P_max * (1 - maintenance_t[t]), name=f"gas_cold_maint_{uid}_{t}") # Math: 约束(7)：气电冷备用非检修上限约束\quad R^{cold}_{i,t}\le P^{max}_i(1-m_{i,t})（m 为外生输入，计划检修机组不计冷备用）

            # ── 3.5 构建时序目标成本累加：燃料、启停、碳排放（Δt=1h，耗气量不再乘时间步长） ──
            gas_consumption_t = P[uid, t] * gas_consumption_unit # Math: 成本(1)：耗气量\quad Q_{i,t}=q_i\cdot P_{i,t}\cdot\Delta t（q 为单位发电气耗，标立方米/万千瓦时）
            fuel_cost_t = gas_consumption_t * gas_price # Math: 成本(1)：燃料成本\quad C^{fuel}_{i,t}=Q_{i,t}\cdot c^{gas}_i（c^{gas}_i 为到厂天然气单价，万元/Nm³；三方均线性，无折线化对象，结构对齐煤电煤耗表达式×标煤价）
            ss_cost = startup_cost * y_st[uid, t] + shutdown_cost * y_sd[uid, t] # Math: 成本(3)：启停成本\quad C^{st}_i⋅ y^{st}_{i,t}+C^{sd}_i⋅ y^{sd}_{i,t}
            carbon_cost_t = gas_consumption_t * (co2_factor_power / gas_consumption_unit) * co2_price / 1e4 # Math: 成本(4)：碳排放成本\quad C^{CO2}_{i,t}=Q_{i,t}\cdot\gamma^{gas}_i\cdot c^{CO2}/10^4（\gamma^{gas}_i=\gamma^{power}_i/q_i 单位天然气排放因子；代数上等价 \gamma^{power}_i\cdot P_{i,t}\cdot c^{CO2}/10^4，MATLAB L1459 同口径；÷1e4 折万元）

            total_cost = total_cost + fuel_cost_t + ss_cost + carbon_cost_t


        # ── 3.6 构建年度约束：最小连续启停（统一煤电前向窗编码，尾端按窗口超出周期不加） ──
        for t in range(T):
            if t + min_up_h <= T:
                sum_u = 0.0
                for tau in range(t, t + min_up_h):
                    sum_u = sum_u + u[uid, tau]
                model.add_constr(sum_u >= min_up_h * y_st[uid, t], name=f"gas_min_up_{uid}_{t}") # Math: 约束(5)：最小连续开机时间 \quad \sum_{\tau=t}^{t+T^{up}_i-1} u_{i,\tau} \ge T^{up}_i \cdot y^{st}_{i,t}（T^{up}_i 为最小连续开机小时数 min\_up\_h；t 时刻启动则 [t, t+T^{up}_i-1] 内 u 全为 1。Word (5) 为滚动时间窗累计式，与前向窗等价，编码统一煤电）
            else:
                sum_u = 0.0
                for tau in range(t, T):
                    sum_u = sum_u + u[uid, tau]
                model.add_constr(sum_u >= (T - t) * y_st[uid, t], name=f"gas_min_up_{uid}_{t}") # Math: 约束(5)*：最小连续开机时间尾端截断（2026-11-11 同步方案 #5，对齐 MATLAB 回望式：末 T^{up}_i-1 小时内启动须保持开机到周期末）\quad \sum_{\tau=t}^{T-1} u_{i,\tau} \ge (T-t) \cdot y^{st}_{i,t}
            if t + min_down_h <= T:
                sum_1_minus_u = 0.0
                for tau in range(t, t + min_down_h):
                    sum_1_minus_u = sum_1_minus_u + (1 - u[uid, tau])
                model.add_constr(sum_1_minus_u >= min_down_h * y_sd[uid, t], name=f"gas_min_down_{uid}_{t}") # Math: 约束(6)：最小连续停机时间 \quad \sum_{\tau=t}^{t+T^{down}_i-1} (1-u_{i,\tau}) \ge T^{down}_i \cdot y^{sd}_{i,t}（T^{down}_i 为最小连续停机小时数 min\_down\_h；其余同约束(5)）
            else:
                sum_1_minus_u = 0.0
                for tau in range(t, T):
                    sum_1_minus_u = sum_1_minus_u + (1 - u[uid, tau])
                model.add_constr(sum_1_minus_u >= (T - t) * y_sd[uid, t], name=f"gas_min_down_{uid}_{t}") # Math: 约束(6)*：最小连续停机时间尾端截断（同约束(5)*）\quad \sum_{\tau=t}^{T-1} (1-u_{i,\tau}) \ge (T-t) \cdot y^{sd}_{i,t}

    return total_cost
