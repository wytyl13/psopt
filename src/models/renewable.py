#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:23
@Author  : niyilong and zhaotianhe
@File    : renewable.py

新能源（风电、光伏）运行模型构建模块。

Word 对应关系：
- 2.3.1「风电出力模型」：出力约束、固定运行维护成本、弃风惩罚成本；
- 2.3.2「光伏出力模型」：出力约束、固定运行维护成本、弃光惩罚成本。

Word 按省份 p、分区 r 建模；代码在单个分区内进一步按场站 uid 建模，
对同一分区内全部场站求和后与 Word 的分区级模型等价。

	单位约定：功率为万千瓦，电量为万千瓦时，成本为万元；JSON 中
available_t 是最大可用功率的有名值，不是标幺值。
"""


from ..core.model import Model
from ..core.expr import Expr

def build_renewable(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建风电、光伏的出力约束及运行成本表达式。"""

    # ==================== 1. 系统参数与 Word 索引映射 ====================
    # Word 中 t 为调度时段、Δt 为单个调度时段长度；代码分别使用 range(T) 和 dt 表示。
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    total_cost = 0.0

    # ==================== 2. 风电、光伏决策变量 ====================
    # res_type=wind 对应 Word 2.3.1，res_type=pv 对应 Word 2.3.2；两类资源具有相同的出力分解结构。
    for res_type in ["wind", "pv"]:
        farms = zone_data.get(res_type, {}).get("farms", [])
        if not farms:
            continue
            
        uids = [f["uid"] for f in farms]

	        # Word 2.3.1/2.3.2「出力约束」：P_wind_act/P_pv_act 对应 P^{wind/pv}_{p,r,t}，表示实际并网出力；lb=0 实现非负约束 P^{wind/pv}_{p,r,t}>=0。
        P_act = model.add_var(f"P_{res_type}_act", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 2.3.1/2.3.2「出力约束」：P_wind_curt/P_pv_curt 对应 P^{wind/pv,curt}_{p,r,t}，表示弃风/弃光功率；lb=0 实现非负约束 P^{wind/pv,curt}_{p,r,t}>=0。
        P_curt = model.add_var(f"P_{res_type}_curt", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')

        # ==================== 3. 场站约束与运行成本 ====================
        # 代码按场站 uid 建立约束与成本；对分区内全部 uid 求和后，即得到 Word 中省份 p、分区 r 级的风电或光伏模型。
        for farm in farms:
            uid = farm["uid"]

	            # Word「风电/光伏总装机容量」：p_nom 对应 P^{wind/pv,N}_{p,r} 的场站级细化值，单位万千瓦，用于计算固定运维成本。
            p_nom = farm["p_nom_wan_kw"]
            st = farm["static"]

	            # Word「风电/光伏最大可用功率」：available_t[t] 对应 P^{wind/pv,avail}_{p,r,t} 的场站级细化值，是 JSON 直接给出的万千瓦有名值，无需再乘装机容量。
            avail_t = farm["timeseries"]["available_t"]

	            # Word 成本参数：om_cost 为单位装机容量固定运维成本，curt_penalty 为单位弃风/弃光电量惩罚成本。
            om_cost = st["om_wan_yuan_per_wan_kw_year"]
            curt_penalty = st["curtail_penalty_wan_yuan_per_wan_kwh"]

            # Word 2.3.1/2.3.2「固定运行维护成本」：单场站成本为 C^{wind/pv,om}_i=c^{wind/pv,om}_i*P^{wind/pv,N}_i，按装机容量计取一次，不随时段重复累计。
            total_cost = total_cost + om_cost * p_nom

            for t in range(T):
                # p_avail 是当前场站在时段 t 的最大可用功率 P^{wind/pv,avail}_{i,t}，单位万千瓦。
                p_avail = avail_t[t]

                # Word 2.3.1/2.3.2「出力约束」：实际并网出力与弃风/弃光功率之和等于最大可用功率，即 P^{wind/pv}_{p,r,t}+P^{wind/pv,curt}_{p,r,t}=P^{wind/pv,avail}_{p,r,t}。
                model.add_constr(
                    P_act[uid, t] + P_curt[uid, t] == p_avail,
                    name=f"{res_type}_balance_{uid}_{t}"
                )

                # Word 2.3.1/2.3.2「弃风/弃光惩罚成本」：逐时成本为 c^{wind/pv,curt}_i*P^{wind/pv,curt}_{i,t}*Δt，代码在场站和时段循环中完成求和。
                total_cost = total_cost + P_curt[uid, t] * curt_penalty * dt

    # 返回风电、光伏固定运维成本与弃风、弃光惩罚成本之和，供系统总目标函数统一汇总。
    return total_cost