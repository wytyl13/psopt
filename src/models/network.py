#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 14:29
@Author  : niyilong and weiyutao
@File    : network.py

网络模块：分区功率平衡与跨区/跨省交换功率建模。

大类：
- 汇总侧：发电侧出力汇总（9 电源 + 4 储能，13 组取数名单见网络对照文档）、
  分区净受入汇总
- 决策变量：省内断面线路功率 P_line、省间互济通道 F_inter、省级净送出正部
  P_inter_export（通道空表不激活）；既定跨省计划曲线为外生参数，非变量
- 约束族：线路正/反向容量、互济正/反向容量、省级净送出正部线性化、最终功率平衡
- 成本段：省间互济惩罚（空通道时 0.0）

对应文档：
- Word《全部模型汇总-1106(5)》2.5 电网侧资源优化配置模型（跨省跨区送电曲线
  模型 2.5.1、省内断面约束 2.5.2、省间互济约束 2.5.3）+ 2.7.1 功率平衡约束；
  互济惩罚成本见 2.1 目标函数 → 省间电力互济惩罚成本
- MATLAB doc/matlab/synergy_hainan_30_quick.m：1.13 省内断面输入 L548–559、
  1.14 既定跨区送电输入 L560–573、1.21 省间互济物理通道 L809–827、
  2.12/2.13 决策变量 L986–1021、3.12 省内断面约束 L1388–1393、
  3.13 省间互济约束 L1394–1402、3.15 负荷及分区功率平衡 L1442–1463、
  4.14 系统成本（互济惩罚 C_inter）L1591–1602

细节参考：doc\网络输入三方对照.md
"""

from ..core.model import Model
from ..core.expr import Expr

def build_network(model: Model, zone_data: dict, sys_data: dict, all_zones_data: dict) -> Expr:
    """构建网络约束（功率平衡、省内断面、省间互济、既定跨省曲线），返回省间互济惩罚成本。

    网络层不产生直接运行成本，返回的 inter_cost 仅为省间互济惩罚（空通道时 0.0）。

    Args:
        model (Model): 代数建模容器。
        zone_data (dict): 当前分区 Zone 的数据字典。
        sys_data (dict): 系统级元数据（inter_zonal 通道配置、求解时段数）。
        all_zones_data (dict): 全量数据字典（当前未使用）。

    Returns:
        Expr: 省间互济惩罚成本表达式（空通道时 0.0）。
    """
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    zone_id = zone_data["zone_id"]


    # ─────────────────────────────────────────────────────────────────────────────
    # 1. 汇总发电侧出力：煤电、气电、核电、生物质、水电、光热（机组），
    #    风电与光伏（场站实际出力）、新能源一体化（对外净出力）
    # ─────────────────────────────────────────────────────────────────────────────
    gen_expr = {t: 0.0 for t in range(T)}

    # 机组型电源：各段 units 累加同名出力变量（键 (uid,t)，13 组取数名单见网络对照文档）；
    # 段无设备时不取变量组（对应模块可能未建，如单模块测试）
    for seg, var_name in [
        ("coal", "P_coal"),
        ("gas", "P_gas"),
        ("nuclear", "P_nuc"),
        ("biomass", "P_bio"),
        ("hydro", "P_hydro"),
        ("csp", "P_csp"),
    ]:
        units = zone_data.get(seg, {}).get("units", [])
        if not units:
            continue
        P = model.get_var(var_name)
        for unit in units:
            for t in range(T):
                gen_expr[t] = gen_expr[t] + P[unit["uid"], t]

    # 风电与光伏（实际出力）
    for res_type in ["wind", "pv"]:
        farms = zone_data.get(res_type, {}).get("farms", [])
        if not farms:
            continue
        P_act = model.get_var(f"P_{res_type}_act")
        for farm in farms:
            for t in range(T):
                gen_expr[t] = gen_expr[t] + P_act[farm["uid"], t]

    # 新能源一体化（对外净出力 P_fr_out，站内充电已在站内平衡扣除）
    stations = zone_data.get("re_integrated", {}).get("stations", [])
    if stations:
        P_fr = model.get_var("P_fr_out")
        for st_data in stations:
            for t in range(T):
                gen_expr[t] = gen_expr[t] + P_fr[st_data["uid"], t]


    # ─────────────────────────────────────────────────────────────────────────────
    # 2. 汇总储能净出力（放电 − 充电）：电池、抽蓄、氢储能、压气储能
    # ─────────────────────────────────────────────────────────────────────────────
    for seg, var_d, var_c in [
        ("battery", "P_bat_d", "P_bat_c"),
        ("pumped_hydro", "P_ps_g", "P_ps_p"),
        ("hydrogen", "P_h2_fc", "P_h2_el"),
        ("caes", "P_caes_d", "P_caes_c"),
    ]:
        units = zone_data.get(seg, {}).get("units", [])
        if not units:
            continue
        P_d = model.get_var(var_d)
        P_c = model.get_var(var_c)
        for unit in units:
            for t in range(T):
                gen_expr[t] = gen_expr[t] + P_d[unit["uid"], t] - P_c[unit["uid"], t]


    # ─────────────────────────────────────────────────────────────────────────────
    # 3. 省内断面（跨区通道inter_zonal）交换功率：包含输入数据读取、为每条送受电路线构建决策变量、送受电容量约束和
    # 汇总分区净受入，inter_zonal.lines
    # ─────────────────────────────────────────────────────────────────────────────

    net_import = {t: 0.0 for t in range(T)} # 本分区每小时从外部净受进的电力（正=受入、负=送出）
    inter_zonal = sys_data.get("inter_zonal", {})
    lines = inter_zonal.get("lines", []) # 系统级送受电配置
    if len(lines) > 0:
        
        # ── 3.1 构建送受电决策变量 ──
        try:
            P_line = model.get_var("P_line")
        except KeyError: # 确保每个分区调用一次
            P_line = model.add_var(
                "P_line", 
                index_set=[(line["name"], t) for line in lines for t in range(T)], 
                lb=-float('inf'), ub=float('inf'), vtype='C'
            ) # 正值 = 从 from 送往 to；键=线路名（同 uid 键法），并行线路各有各的变量，映射时自然相加


            # ── 3.2 容量约束 ──
            for line in lines:
                name = line["name"]
                cap_f = line["capacity_fwd_wan_kw"] # 正向上限
                cap_r = line["capacity_rev_wan_kw"] # 反向上限
                for t in range(T):
                    model.add_constr(P_line[name, t] <= cap_f, name=f"line_f_max_{name}_{t}") # Math: 省断面容量约束（正向）：\quad P^{line}_{l,t} \le \bar{P}^{fwd}_{l}
                    model.add_constr(P_line[name, t] >= -cap_r, name=f"line_r_max_{name}_{t}") # Math: 省内断面容量约束（反向）：\quad P^{line}_{l,t} \ge -\bar{P}^{rev}_{l}


        # ── 3.3 汇总分区净受入 （绘图）──
        for line in lines: # 汇总到当前分区的净受入
            if line["to_zone"] == zone_id:
                for t in range(T):
                    net_import[t] = net_import[t] + P_line[line["name"], t]
            elif line["from_zone"] == zone_id:
                for t in range(T):
                    net_import[t] = net_import[t] - P_line[line["name"], t]


    # ─────────────────────────────────────────────────────────────────────────────
    # 4. 省间互济通道（本省与外省之间的联络线，模型自己决定每小时通过它买入/卖出多少电力）inter_zonal.inter_provincial_channels
    # 海南算力无省间互济，区别于下一节既定跨省计划曲线——那个是外生参数不参与优化，最后也要汇总分区级净受入？
    # ─────────────────────────────────────────────────────────────────────────────

    channels = inter_zonal.get("inter_provincial_channels", [])
    inter_cost = 0.0
    if len(channels) > 0:
        
        # ── 4.1 构建变量：通道交换功率 F_inter ──
        try:
            F_inter = model.get_var("F_inter")
        except KeyError:
            F_inter = model.add_var(
                "F_inter",
                index_set=[(ch["name"], t) for ch in channels for t in range(T)],
                lb=-float('inf'), ub=float('inf'), vtype='C'
            ) # 正值 = 沿参考方向 from→to 输送；键=通道名（同 P_line 键法）


            # ── 4.2 构建省间约束（正/反向容量）和省级净送出正部惩罚成本 ──
            # 2026-11-11 同步方案 #7a：惩罚由通道绝对流量（一进一出各罚）改为省级净送出
            # 正部（一省多通道可抵消），对齐 MATLAB P_inter_export/C_inter_penalty；
            # 删 F_inter_abs 变量与绝对值线性化族（Python 无过网费键，无成本挂靠）
            c_inter = sys_data["system"]["static"]["inter_export_penalty_wan_yuan_per_wan_kwh"] # 净送出惩罚单价（channels 非空时必填）

            for ch in channels:
                name = ch["name"]
                cap_f = ch["capacity_fwd_wan_kw"] # 正向（from→to）上限
                cap_r = ch["capacity_rev_wan_kw"] # 反向上限
                for t in range(T):
                    model.add_constr(F_inter[name, t] <= cap_f, name=f"inter_f_max_{name}_{t}") # Math: 省间互济能力约束（正向）：\quad F^{inter}_{h,t} \le \bar{F}^{fwd}_{h}
                    model.add_constr(F_inter[name, t] >= -cap_r, name=f"inter_r_max_{name}_{t}") # Math: 省间互济能力约束（反向）：\quad F^{inter}_{h,t} \ge -\bar{F}^{rev}_{h}

            # 省级净受入（仅优化通道；外生跨省计划曲线不计入，MATLAB P_inter_province 同口径）
            zone2prov = {z["zone_id"]: z["province_id"] for z in all_zones_data["zones"]}
            prov_net = {} # {province_id: {t: 该省通道净受入表达式}}，正=净受入、负=净送出
            for ch in channels:
                p_to = zone2prov[ch["to_zone"]]
                p_from = zone2prov[ch["from_zone"]]
                if p_to == p_from:
                    continue # 同省通道两端反号抵消，对省级净送出贡献为 0
                for p in (p_to, p_from):
                    prov_net.setdefault(p, {t: 0.0 for t in range(T)})
                for t in range(T):
                    prov_net[p_to][t] = prov_net[p_to][t] + F_inter[ch["name"], t]
                    prov_net[p_from][t] = prov_net[p_from][t] - F_inter[ch["name"], t]

            # 省级净送出正部（lb=0 即 P_exp ≥ 0，线性化第二条 ≥ −净受入 逐省逐时一行）
            P_inter_export = model.add_var(
                "P_inter_export",
                index_set=[(p, t) for p in prov_net for t in range(T)],
                lb=0.0, ub=float('inf'), vtype='C'
            )
            for p in prov_net:
                for t in range(T):
                    model.add_constr(P_inter_export[p, t] >= -prov_net[p][t], name=f"inter_export_{p}_{t}") # Math: 省级净送出正部线性化：\quad P^{exp}_{prov,t} \ge -\sum_{h}\sigma_{prov,h} F^{inter}_{h,t}（净受入为负即净送出时取正部；σ 为通道端点符号，to 端 +1、from 端 −1）
                    inter_cost = inter_cost + P_inter_export[p, t] * dt * c_inter
                    # Math: 省间互济惩罚成本（省级净送出口径）：\quad C^{inter}=\Delta t \, c_{exp}\sum_{prov,t} P^{exp}_{prov,t}

        # ── 4.3 汇总分区净受入 ──
        for ch in channels:
            if ch["to_zone"] == zone_id:
                for t in range(T):
                    net_import[t] = net_import[t] + F_inter[ch["name"], t]
            elif ch["from_zone"] == zone_id:
                for t in range(T):
                    net_import[t] = net_import[t] - F_inter[ch["name"], t]


    # ─────────────────────────────────────────────────────────────────────────────
    # 5. 既定跨省送受电计划曲线 inter_zonal.inter_provincial_schedule，外省参数，不参与优化
    # ─────────────────────────────────────────────────────────────────────────────
    inter_prov = inter_zonal.get("inter_provincial_schedule", {}).get("schedules", [])
    for sch in inter_prov:
        # 匹配本分区：跨省通道一端是本省分区、另一端是省外，from/to 谁是本端都算命中
        if sch.get("from_zone") == zone_id or sch.get("to_zone") == zone_id:
            power_t = sch.get("power_wan_kw_t", [])
            if len(power_t) != T:
                raise ValueError(
                    f"跨省计划曲线长度错误：通道 {sch.get('channel_id')} "
                    f"({sch.get('from_zone')} -> {sch.get('to_zone')}) "
                    f"长度 {len(power_t)}，应为 {T}"
                )

            for t in range(T):
                net_import[t] = net_import[t] + power_t[t]


    # ─────────────────────────────────────────────────────────────────────────────
    # 6. 最终功率平衡：获取实际负荷和失负荷决策变量
    # ─────────────────────────────────────────────────────────────────────────────

    actual_load = model.get_var("actual_load")
    P_shed = model.get_var("P_shed")
    for t in range(T):
        model.add_constr(
            gen_expr[t] + net_import[t] + P_shed[(zone_id, t)] == actual_load[(zone_id, t)],
            name=f"power_balance_{zone_id}_{t}"
        ) # Math: 功率平衡约束：本分区自己发的电+从外面净受入的电+切掉的负荷=实际负荷


    return inter_cost
