#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/06 21:20
@Author  : niyilong and weiyutao
@File    : load.py

负荷侧协同模型构建模块：企业级需求响应（可削减/可转移）、失负荷惩罚、
修正后实际负荷的计算。

大类：
- 决策变量：分区级失负荷 P_shed、企业级削减 P_dr_cut（转移 P_shift 占位）、
  派生实际负荷 actual_load（非决策变量，供其他模块取数）
- 约束族：削减功率上限（邀约×潜力）、日电量/年电量限额、实际负荷等式、
  失负荷物理边界
- 成本段：失负荷惩罚、削减调用、DR 固定运维

对应文档：
- Word《全部模型汇总-1106(5)》2.6 用电侧协同模型（可削减负荷约束、可转移
  负荷约束）；失负荷惩罚成本见 2.1 目标函数 → 失负荷惩罚成本
- MATLAB doc/matlab/synergy_hainan_30_quick.m：1.20 企业需求响应及失负荷输入
  L728–808、2.12/2.13 决策变量 L986–1021、3.14 企业需求响应约束 L1403–1441、
  3.15 负荷及分区功率平衡 L1442–1463、4.12 需求响应成本 L1573–1577、
  4.14 系统成本（失负荷 C_shed）L1591–1602

细节参考：doc\负荷输入三方对照.md
"""

import math

from ..core.model import Model
from ..core.expr import Expr, sum_exprs

def build_load_and_dr(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建负荷侧与需求响应约束，返回成本表达式。

    削减模型只有功率上限、日电量和年电量三条约束，没有时长约束。

    Args:
        model (Model): 代数建模容器。
        zone_data (dict): 单个分区 Zone 的数据字典。
        sys_data (dict): 系统级元数据（求解时段数、步长）。

    Returns:
        Expr: 负荷侧成本表达式（失负荷惩罚 + 削减调用 + DR 固定运维）。
    """
    
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]

    # ──────────────────────────────────────────
    # 1. 获取省内分区级输入：企业级数据、失负荷成本
    # ──────────────────────────────────────────

    load_data = zone_data["load"]
    zone_id =  zone_data["zone_id"]
    st = load_data["static"]
    ts = load_data["timeseries"]
    base_load_t = ts["p_load_wan_kw_t"]
    
    shed_penalty = st["shed_penalty_wan_yuan_per_wan_kwh"]
    companies = zone_data.get("demand_response", {}).get("companies", [])
    
    
    # ─────────────────────────────────────────────────────────
    # 2. 添加省内分区级决策变量：失负荷（考虑省内分区）、实际负荷（
    # 考虑省内分区，非决策变量，是为了其它模块调用方便）
    # ─────────────────────────────────────────────────────────
    P_shed = model.add_var("P_shed", index_set=[(zone_id, t) for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    actual_load = model.add_var("actual_load", index_set=[(zone_id, t) for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
    
    total_cost = 0.0
    cost_items = []  # O(N²) 链式累加改列表收集，循环后 sum_exprs 二分合并（2026-11-22）
    for t in range(T):
        cost_items.append(P_shed[(zone_id, t)] * dt * shed_penalty) # Math: 失负荷成本：C^{shed}_{i,t}=P^{shed}_{i,t}⋅ Δ t ⋅ shedpenalty_i

    # 汇总该分区中所有企业的总调减功率，用于修正负荷
    total_cut_t = {t: 0.0 for t in range(T)}
    total_shift_out_t = {t: 0.0 for t in range(T)}
    total_shift_in_t = {t: 0.0 for t in range(T)}

    # ─────────────────────────────────────
    # 3. 构建企业级输入、决策变量、约束和成本：
    # ─────────────────────────────────────
    
    for comp in companies:
        
        # —— 3.1. 获取企业级输入：削减或转移相关的约束、逐小时邀约、成本参数、企业类型 ——
        uid = comp["uid"]
        comp_type = comp["type"]
        cst = comp["static"]
        cts = comp["timeseries"]
        avail_t = cts["available_t"] # 逐小时邀约（1 可削减（转移）/0 不可削减（转移））
        max_potential = cst["max_potential_wan_kw"] # 同一小时最多能削多少功率（企业级静态参数，配合逐小时可削减最大功率）
        cost_items.append(cst["fixed_om_wan_yuan"] * T / 8760) # 固定运维费成本（企业参与需求响应的年度固定费用，按本周期小时数折算，MATLAB fixedCostScale 口径，2026-11-11 同步方案 #6）

        # —— 3.2. 构建削减相关的输入、约束和成本：——
        if comp_type == "cut":

            # —— 3.2.1. 全周期可削减负荷功率相关的输入、约束和成本 ——
            cut_max_t = cts["cut_max_wan_kw_t"] # 可削减的最大功率
            P_cut = model.add_var("P_dr_cut", index_set=[(uid, t) for t in range(T)], lb=0.0, ub=float('inf'), vtype='C') # 实际削减功率
            z_cut = model.add_var("z_dr_cut", index_set=[(uid, t) for t in range(T)], lb=0.0, ub=1.0, vtype='B') # 削减响应小时状态（1=该小时在响应）（MATLAB z_cut_enterprise；2026-12-18 起不再用于限制单次连续响应时长）

            for t in range(T):
                model.add_constr(
                    P_cut[uid, t] <= min(cut_max_t[t], max_potential) * z_cut[uid, t],
                    name=f"dr_cut_max_{uid}_{t}"
                ) # Math: 可削减负荷功率约束（Word 2.6）：\quad P^{cut}_{i,t}\le min(P^{cutmax}_{i,t}, P^{maxpot}_i)⋅ z^{cut}_{i,t}（2026-11-11 同步方案 #1：邀约标记改乘响应状态 z，邀约外 z=0 由下行保证，MATLAB 同款）
                model.add_constr(
                    z_cut[uid, t] <= avail_t[t],
                    name=f"dr_cut_z_avail_{uid}_{t}"
                ) # Math: 响应状态受邀约约束（MATLAB 同款）：\quad z^{cut}_{i,t}\le 邀约_{i,t}（未受邀小时 z=0，削减置零）
                cost_items.append(P_cut[uid, t] * dt * cst["cost_wan_yuan_per_wan_kwh"]) # Math: 削减成本：\quad C^{cut}_{i, t}=P^{cut}_{i,t}⋅ Δ t ⋅ cost_{i}

                total_cut_t[t] = total_cut_t[t] + P_cut[uid, t]

            # 单次连续响应时长不限制（2026-12-18 删最大响应时长滑窗约束 dr_cut_dur：企业申报邀约后须执行，
            # 对方 2026-12-16 已删；不再读 max_response_duration_h，见 DECISIONS 同日条）

            # 最小连续响应时长（对方 12 月包 L1466-1473）：t 时段启动（z_t − z_{t−1} = 1）则其后 Lmin−1 个时段保持响应，周期末尾按剩余时段截断
            Lmin = math.ceil(cst["min_response_duration_h"] / dt - 1e-9) # Lmin=ceil(最小响应时长/步长)；Lmin≤1 时无约束
            for k in range(1, min(Lmin, T)):
                for t in range(T - k):
                    z_prev = z_cut[uid, t - 1] if t > 0 else 0.0 # t=0 的上一时段按未响应（0）计
                    model.add_constr(z_cut[uid, t + k] - z_cut[uid, t] + z_prev >= 0,
                                     name=f"dr_cut_min_{uid}_{t}_{k}") # Math: 最小响应时长约束：\quad z^{cut}_{i,t+k} \ge z^{cut}_{i,t} - z^{cut}_{i,t-1}


            # —— 3.2.2. 单日可削减负荷功率相关的输入（日限额）、约束 ——
            # 已注释（2026-11-10 用户定暂不启用；JSON daily_cut_max_yi_kwh 键保留，恢复时取消注释）
            # daily_max = cst.get("daily_cut_max_yi_kwh", None)
            # if daily_max is not None:
            #     # 将亿千瓦时转为万千瓦时
            #     daily_max_wan = daily_max * 10000.0 # 亿 -> 万
            #     for day in range(0, T, 24):
            #         day_sum = 0.0
            #         for t in range(day, min(day + 24, T)):
            #             day_sum = day_sum + P_cut[uid, t] * dt
            #         model.add_constr(day_sum <= daily_max_wan, name=f"dr_daily_max_{uid}_{day}") # Math: 日削减电量约束（Word 2.6，Word 公式为分区级，实现跟 MATLAB 取企业级）：\quad \sum_{\tau \in D_d} P^{cut}_{i,\tau} \cdot \Delta t \le E^{day\_max}_{i}（D_d 为第 d 个日周期的 24 小时集合；E^{day\_max}_i 为企业 i 的日削减限额，常数）


            # —— 3.2.3. 年度可削减负荷功率相关的输入、约束
            annual_max = cst.get("annual_cut_max_yi_kwh", None)
            if annual_max is not None:
                annual_max_wan = annual_max * 10000.0
                year_sum = sum_exprs(P_cut[uid, t] * dt for t in range(T))
                model.add_constr(year_sum <= annual_max_wan, name=f"dr_annual_max_{uid}") # Math: 年度削减电量约束（Word 2.6，资源级，三方同构）：\quad \sum_{t \in T} P^{cut}_{i,t} \cdot \Delta t \le E^{year\_max}_{i}（T 为全年时段集；E^{year\_max}_i 为企业 i 的年度削减限额，常数）


        # —— 3.3. 构建转移相关的输入、约束和成本：——
        elif comp_type == "shift":
            # ---- 可转移负荷模型 (暂不展开复杂时间窗，仅提供占位) ----
            # 若前端传入数据，后续可在此扩展。为保持模型总电量守恒，此处暂不加变量进入总平衡。
            # 提示：如启用，需构建 P_shift_out 与 P_shift_in 变量，并用等式约束保证总电量守恒。
            pass


    # ─────────────────────────────────────────────────────────────────────────────
    # 4. 构建实际负荷约束（其实对实际负荷无约束，属于派生变量）：
    # ─────────────────────────────────────────────────────────────────────────────
    
    for t in range(T):
        model.add_constr(
            actual_load[(zone_id, t)] == base_load_t[t] - total_cut_t[t] - total_shift_out_t[t] + total_shift_in_t[t],
            name=f"load_balance_{zone_id}_{t}"
        ) # Math: 实际负荷=原始负荷-削减-转出+转入

        # 添加大于等于0-------------------------------
        model.add_constr(
            P_shed[zone_id, t] <= actual_load[zone_id, t],
            name=f"shed_bound_{zone_id}_{t}"
        ) # Math: 失负荷物理边界约束：\quad P^{shed}_{z,t} \le P^{actual}_{z,t}


    total_cost = sum_exprs(cost_items)
    return total_cost
