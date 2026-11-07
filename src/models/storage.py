#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/07 16:26
@Author  : niyilong and zhaotianhe
@File    : storage.py

独立储能运行模型构建模块。

对应 Word《全部模型汇总-1103》2.2.2“储能侧运行模型”，包括电化学储能、
氢储能、压缩空气储能和抽水蓄能的状态变量、运行约束及成本。

	索引与单位约定：uid 唯一标识 Word 中省份 p、分区 r 下的设备 i，t 为调度时段；
功率为万千瓦，电量为万千瓦时，储氢质量为 kg，成本为万元。
"""

from ..core.model import Model
from ..core.expr import Expr

def build_storage(model: Model, zone_data: dict, sys_data: dict) -> Expr:
    """构建四类独立储能的变量、约束及成本表达式。"""
    T = sys_data["system"]["periods"]
    dt = sys_data["system"]["timestep_h"]
    total_cost = 0.0

    # ==================== 1. Word“电化学储能运行模型” ====================
    bat_units = zone_data.get("battery", {}).get("units", [])
    if bat_units:
        uids = [u["uid"] for u in bat_units]
	        # Word 二（1）（3）：P_bat_c[uid,t] 对应 P^bat,ch_{p,r,i,t}，表示充电功率。
        P_c = model.add_var("P_bat_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（1）（4）：P_bat_d[uid,t] 对应 P^bat,dis_{p,r,i,t}，表示放电功率。
        P_d = model.add_var("P_bat_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（1）（2）：E_bat[uid,t] 对应 E^bat_{p,r,i,t}，表示时段末储存能量。
        E = model.add_var("E_bat", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（3）（6）：u_bat_c[uid,t] 对应 u^bat,ch_{p,r,i,t}，1 表示处于充电状态。
        u_c = model.add_var("u_bat_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（4）（6）：u_bat_d[uid,t] 对应 u^bat,dis_{p,r,i,t}，1 表示处于放电状态。
        u_d = model.add_var("u_bat_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（4）（5）：R_bat_hot[uid,t] 对应 R^bat_{p,r,i,t}，表示可提供的向上热备用容量。
        R_hot = model.add_var("R_bat_hot", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（7）：E_bat_initial[uid] 对应 E^bat,initial_i；JSON 不提供初始 SOC，由求解器在 SOC 上下限内确定。
        E_initial = model.add_var("E_bat_initial", index_set=uids, lb=0.0, ub=float('inf'), vtype='C')
        
        for unit in bat_units:
            uid = unit["uid"]
            p_nom = unit["power_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]
            
            eta_c = st["eta_charge"]
            eta_d = st["eta_discharge"]
            self_dis = st["self_discharge_per_h"]
            e_min = e_nom * st["soc_min"]
            e_max = e_nom * st["soc_max"]
            capex_total = p_nom * st["capex_power_wan_yuan_per_wan_kw"] + e_nom * st["capex_energy_wan_yuan_per_wan_kwh"]

	            # Word 二（2）（7）“储能量上下限/初始及周期末储能量约束”：SOC_min*E^rated<=E_initial<=SOC_max*E^rated；将缺失的初始 SOC 作为决策变量而非 JSON 入参。
            model.add_constr(E_initial[(uid,)] >= e_min, name=f"bat_initial_min_{uid}")
            model.add_constr(E_initial[(uid,)] <= e_max, name=f"bat_initial_max_{uid}")
            
	            # Word 三（一）（4）“固定运维成本”；当前数据采用比例法，代码使用 C_fom=om_ratio*(c_P*P_rated+c_E*E_rated)。
            total_cost = total_cost + capex_total * st["om_ratio_per_year"]
            
            for t in range(T):
	                # Word 二（3）“充电功率约束”：0<=P^ch_t<=P^rated*u^ch_t；非负性由变量下界实现，以下约束实现上限。
                model.add_constr(P_c[uid, t] <= p_nom * u_c[uid, t], name=f"bat_ch_max_{uid}_{t}")
	                # Word 二（4）“放电功率及热备用约束”中的放电功率限制：0<=P^dis_t<=P^rated*u^dis_t。
                model.add_constr(P_d[uid, t] <= p_nom * u_d[uid, t], name=f"bat_dis_max_{uid}_{t}")
	                # Word 二（6）“充放电互斥约束”：u^ch_t+u^dis_t<=1；两个状态均为 0 时设备待机。
                model.add_constr(u_c[uid, t] + u_d[uid, t] <= 1, name=f"bat_mutex_{uid}_{t}")

                if st.get("can_provide_hot_reserve", False):
	                    # Word 二（4）“放电功率及热备用约束”：P^dis_t+R^bat_t<=P^rated*(1-u^ch_t)，保证充电时不提供放电型备用。
                    model.add_constr(P_d[uid, t] + R_hot[uid, t] <= p_nom * (1 - u_c[uid, t]), name=f"bat_hot_power_{uid}_{t}")
	                    # Word 二（5）“热备用的能量可用性约束”：R^bat_t*dt<=eta_dis*(E_t-SOC_min*E_rated)，备用持续时间取一个调度时段 dt。
                    model.add_constr(R_hot[uid, t] * dt <= eta_d * (E[uid, t] - e_min), name=f"bat_hot_energy_{uid}_{t}")
                else:
	                    # 工程实现约束：can_provide_hot_reserve=False 时设备不参与热备用，固定 R^bat_t=0。
                    model.add_constr(R_hot[uid, t] == 0, name=f"bat_hot_disabled_{uid}_{t}")
                
                if t == 0:
	                    # Word 二（1）“充放电模型”：E_t=(1-sigma)E_{t-1}+(eta_ch*P^ch_t-P^dis_t/eta_dis)*dt；首时段以 E_initial 代替 E_{t-1}。
                    model.add_constr(E[uid, t] == E_initial[(uid,)] * (1 - self_dis) + P_c[uid, t] * eta_c * dt - P_d[uid, t] / eta_d * dt, name=f"bat_soc_init_{uid}_{t}")
                else:
	                    # Word 二（1）“充放电模型”：E_t=(1-sigma)E_{t-1}+(eta_ch*P^ch_t-P^dis_t/eta_dis)*dt。
                    model.add_constr(
                        E[uid, t] == E[uid, t-1] * (1 - self_dis) + P_c[uid, t] * eta_c * dt - P_d[uid, t] / eta_d * dt,
                        name=f"bat_soc_bal_{uid}_{t}"
                    )
                if t == T - 1:
	                    # Word 二（7）“初始及周期末储能量约束”：E_T=E_initial；E_initial 为求解器确定的初始储能量决策变量。
                    model.add_constr(E[uid, t] == E_initial[(uid,)], name=f"bat_soc_final_{uid}_{t}")

	                # Word 二（2）“储能量上下限约束”下限：SOC_min*E^rated<=E_t。
                model.add_constr(E[uid, t] >= e_min, name=f"bat_soc_min_{uid}_{t}")
	                # Word 二（2）“储能量上下限约束”上限：E_t<=SOC_max*E^rated。
                model.add_constr(E[uid, t] <= e_max, name=f"bat_soc_max_{uid}_{t}")
                
	                # Word 三（一）（1）“老化成本”：E_throughput=sum_t(P^ch_t+P^dis_t)*dt，N_eq=E_throughput/(2E^rated)，L=N_eq/N_cycle，C_deg=replacement_factor*capex*L；代码按时段累加其等价形式。
                cycle_life = st["cycle_life"]
                deg_cost = (P_c[uid, t] + P_d[uid, t]) * 0.5 * dt / (e_nom * cycle_life) * capex_total * st.get("replacement_factor", 1.0)
                total_cost = total_cost + deg_cost

    # ==================== 2. Word“抽水蓄能运行模型” ====================
    ps_units = zone_data.get("pumped_hydro", {}).get("units", [])
    if ps_units:
        uids = [u["uid"] for u in ps_units]
        zone_id = zone_data["zone_id"]
	        # Word 二（2）（6）：P_ps_g[uid,t] 对应 P^ps,g_{p,r,i,t}，表示抽蓄机组发电功率。
        P_g = model.add_var("P_ps_g", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（3）（6）：P_ps_p[uid,t] 对应 P^ps,p_{p,r,i,t}，表示抽蓄机组抽水功率。
        P_p = model.add_var("P_ps_p", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（6）（7）：E_ps[uid,t] 对应 E^ps_{p,r,i,t}，表示时段末上水库等效储能量。
        E = model.add_var("E_ps", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（1）（4）（5）：u_ps_g[uid,t] 对应 u^ps,g_{p,r,i,t}，1 表示机组处于发电状态。
        u_g = model.add_var("u_ps_g", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（1）（3）（4）（5）：u_ps_p[uid,t] 对应 u^ps,p_{p,r,i,t}，1 表示机组处于抽水状态。
        u_p = model.add_var("u_ps_p", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（2）：R_ps_hot[uid,t] 对应 R^ps_{p,r,i,t}，表示抽蓄机组可提供的向上热备用容量。
        R_hot = model.add_var("R_ps_hot", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（8）：E_ps_initial[uid] 对应 E^ps,initial_i；JSON 不提供初始 SOC，由求解器在 SOC 上下限内确定。
        E_initial = model.add_var("E_ps_initial", index_set=uids, lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（5）：u_ps_zone_g[zone_id,t] 对应分区发电方向变量 u^ps,g_{p,r,t}。
        u_zone_g = model.add_var("u_ps_zone_g", index_set=[(zone_id, t) for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（5）：u_ps_zone_p[zone_id,t] 对应分区抽水方向变量 u^ps,p_{p,r,t}。
        u_zone_p = model.add_var("u_ps_zone_p", index_set=[(zone_id, t) for t in range(T)], lb=0.0, ub=1.0, vtype='B')

        for t in range(T):
	            # Word 二（5）“分区抽发运行方向一致性约束”：u^ps,g_{p,r,t}+u^ps,p_{p,r,t}<=1，同一分区不能同时存在发电和抽水方向。
            model.add_constr(u_zone_g[zone_id, t] + u_zone_p[zone_id, t] <= 1, name=f"ps_zone_mutex_{zone_id}_{t}")
        
        for unit in ps_units:
            uid = unit["uid"]
            p_nom = unit["p_nom_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]
            maintenance_t = unit["timeseries"]["maintenance_t"]
            
            eta_g = st["eta_gen"]
            eta_p = st["eta_pump"]
            e_min = e_nom * st["soc_min"]
            e_max = e_nom * st["soc_max"]

	            # Word 二（7）（8）“SOC约束/初始及周期末储能量约束”：SOC_min*E^rated<=E_initial<=SOC_max*E^rated；初始 SOC 缺失时由模型联合优化。
            model.add_constr(E_initial[(uid,)] >= e_min, name=f"ps_initial_min_{uid}")
            model.add_constr(E_initial[(uid,)] <= e_max, name=f"ps_initial_max_{uid}")

	            # Word 二（3）规定变速抽水满足 P^p,min*u^p_t<=P^p_t<=P^p,max*u^p_t；当前数据缺少显式最小、最大抽水功率，因此暂不构建变速模型。
            if st.get("pump_mode") == "variable_speed":
                raise ValueError(
                    f"抽蓄机组 {uid} 为 variable_speed，当前模型暂不支持；"
                    "需补充变速抽水最小、最大功率参数 "
                    "pump_p_min_wan_kw 和 pump_p_max_wan_kw 后再建模。"
                )

	            # Word 三“成本构成”：C_ps,fom=sum_i(c^ps,fom_i*P^ps,rated_i)，此处计算单台机组固定运行维护成本。
            total_cost = total_cost + st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
            
            for t in range(T):
                available = 1 - maintenance_t[t]

	                # Word 二（2）“机组发电功率约束”：0<=P^ps,g_t<=P^ps,g,max*u^ps,g_t；当前以 p_nom 作为最大发电功率。
                model.add_constr(P_g[uid, t] <= p_nom * u_g[uid, t], name=f"ps_gen_max_{uid}_{t}")
	                # Word 二（3）“机组抽水功率约束”定速形式：P^ps,p_t=P^ps,p,rated*u^ps,p_t；变速机组已在上方拦截。
                model.add_constr(P_p[uid, t] == p_nom * u_p[uid, t], name=f"ps_pump_fixed_{uid}_{t}")
	                # Word 二（4）“单机抽发互斥约束”：u^ps,g_t+u^ps,p_t<=1。
                model.add_constr(u_g[uid, t] + u_p[uid, t] <= 1, name=f"ps_mutex_{uid}_{t}")
	                # Word 二（1）“计划检修状态约束”发电侧：u^ps,g_t<=1-maintenance_t，检修时禁止发电。
                model.add_constr(u_g[uid, t] <= available, name=f"ps_gen_maint_{uid}_{t}")
	                # Word 二（1）“计划检修状态约束”抽水侧：u^ps,p_t<=1-maintenance_t，检修时禁止抽水。
                model.add_constr(u_p[uid, t] <= available, name=f"ps_pump_maint_{uid}_{t}")
	                # Word 二（5）“分区抽发运行方向一致性约束”发电关联：u^ps,g_{i,t}<=u^ps,g_{r,t}。
                model.add_constr(u_g[uid, t] <= u_zone_g[zone_id, t], name=f"ps_zone_gen_{uid}_{t}")
	                # Word 二（5）“分区抽发运行方向一致性约束”抽水关联：u^ps,p_{i,t}<=u^ps,p_{r,t}。
                model.add_constr(u_p[uid, t] <= u_zone_p[zone_id, t], name=f"ps_zone_pump_{uid}_{t}")

	                # Word 二（2）“机组发电功率约束”含热备用：P^ps,g_t+R^ps_t<=P^ps,g,max*(1-u^ps,p_t)，抽水时不能提供发电型备用。
                model.add_constr(P_g[uid, t] + R_hot[uid, t] <= p_nom * (1 - u_p[uid, t]), name=f"ps_hot_power_{uid}_{t}")
	                # Word 二（2）热备用的检修限制：R^ps_t<=P^ps,g,max*(1-maintenance_t)，检修时备用容量为 0。
                model.add_constr(R_hot[uid, t] <= p_nom * available, name=f"ps_hot_maint_{uid}_{t}")
	                # Word 二（2）热备用能量可用性约束：R^ps_t*dt<=eta_g*(E_t-SOC_min*E^rated)，持续时间取一个调度时段 dt。
                model.add_constr(R_hot[uid, t] * dt <= eta_g * (E[uid, t] - e_min), name=f"ps_hot_energy_{uid}_{t}")
                
                if t == 0:
	                    # Word 二（6）“储能量平衡约束”：E_t=E_{t-1}+eta_p*P^ps,p_t*dt-P^ps,g_t*dt/eta_g；首时段以 E_initial 代替 E_{t-1}。
                    model.add_constr(E[uid, t] == E_initial[(uid,)] + P_p[uid, t] * eta_p * dt - P_g[uid, t] / eta_g * dt, name=f"ps_soc_init_{uid}_{t}")
                else:
	                    # Word 二（6）“储能量平衡约束”：E_t=E_{t-1}+eta_p*P^ps,p_t*dt-P^ps,g_t*dt/eta_g。
                    model.add_constr(E[uid, t] == E[uid, t-1] + P_p[uid, t] * eta_p * dt - P_g[uid, t] / eta_g * dt, name=f"ps_soc_bal_{uid}_{t}")
                if t == T - 1:
	                    # Word 二（8）“初始及周期末储能量约束”：E_T=E_initial；E_initial 为求解器确定的初始储能量决策变量。
                    model.add_constr(E[uid, t] == E_initial[(uid,)], name=f"ps_soc_final_{uid}_{t}")
                    
	                # Word 二（7）“SOC约束”下限：SOC_min*E^rated<=E_t。
                model.add_constr(E[uid, t] >= e_min, name=f"ps_soc_min_{uid}_{t}")
	                # Word 二（7）“SOC约束”上限：E_t<=SOC_max*E^rated。
                model.add_constr(E[uid, t] <= e_max, name=f"ps_soc_max_{uid}_{t}")

    # ==================== 3. Word“氢储能模型” ====================
    h2_units = zone_data.get("hydrogen", {}).get("units", [])
    if h2_units:
        uids = [u["uid"] for u in h2_units]
	        # Word 二（1）：P_h2_el[uid,t] 对应 P^h2,el_{p,r,i,t}，表示电解槽制氢用电功率。
        P_el = model.add_var("P_h2_el", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（2）：P_h2_fc[uid,t] 对应 P^h2,gen_{p,r,i,t}，表示燃料电池或氢燃机发电功率。
        P_fc = model.add_var("P_h2_fc", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（3）（4）：H2_tank[uid,t] 对应 M^h2_{p,r,i,t}，表示时段末储氢质量（kg）。
        H2 = model.add_var("H2_tank", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（1）（5）：u_h2_el[uid,t] 对应 u^h2,el_{p,r,i,t}，1 表示电解槽运行。
        u_el = model.add_var("u_h2_el", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（2）（5）：u_h2_fc[uid,t] 对应 u^h2,gen_{p,r,i,t}，1 表示氢气发电设备运行。
        u_fc = model.add_var("u_h2_fc", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（6）：H2_initial[uid] 对应 M^h2,initial_i；JSON 不提供初始 SOT，由求解器在 SOT 上下限内确定。
        H2_initial = model.add_var("H2_initial", index_set=uids, lb=0.0, ub=float('inf'), vtype='C')

        for unit in h2_units:
            uid = unit["uid"]
            st = unit["static"]
            p_el_nom = st["electrolyzer_power_wan_kw"]
            p_fc_nom = st["fuelcell_power_wan_kw"]
            tank_cap = st["tank_capacity_kg"]
            
            eta_el = st["electrolyzer_efficiency_kg_per_wan_kwh"]
            eta_fc = st["fuelcell_efficiency_kwh_per_kg"]
            h2_min = tank_cap * st["tank_sot_min"]
            h2_max = tank_cap * st["tank_sot_max"]
            available_t = unit["timeseries"]["available_t"]

	            # Word 二（4）（6）“储氢容量上下限/初始及周期末储氢量约束”：SOT_min*M^rated<=M_initial<=SOT_max*M^rated；初始 SOT 缺失时由模型联合优化。
            model.add_constr(H2_initial[(uid,)] >= h2_min, name=f"h2_initial_min_{uid}")
            model.add_constr(H2_initial[(uid,)] <= h2_max, name=f"h2_initial_max_{uid}")

	            # Word 三（1）“固定运行维护成本”：C_fom=c_el,fom*P_el,rated+c_gen,fom*P_gen,rated+c_tank,fom*M_rated；当前三个字段为 null 时按 0 处理。
            fom_el = st.get("fom_electrolyzer_wan_yuan_per_wan_kw_year") or 0.0
            fom_fc = st.get("fom_fuelcell_wan_yuan_per_wan_kw_year") or 0.0
            fom_tank = st.get("fom_tank_wan_yuan_per_kg_year") or 0.0
            total_cost = total_cost + fom_el * p_el_nom + fom_fc * p_fc_nom + fom_tank * tank_cap

	            # Word 三（2）还定义 C_vom=sum_t(c_el,vom*P_el_t+c_gen,vom*P_gen_t)*dt；当前 JSON 无对应变动运维字段，因此本阶段取 C_vom=0。

            for t in range(T):
	                # Word 二（1）“电解槽制氢模型”功率约束：0<=P^el_t<=P^el,rated*u^el_t；Word 未设置最小运行功率，本阶段不使用 electrolyzer_p_min_ratio。
                model.add_constr(P_el[uid, t] <= p_el_nom * u_el[uid, t], name=f"h2_el_max_{uid}_{t}")
	                # Word 二（2）“氢气发电模型”功率约束：0<=P^gen_t<=P^gen,rated*u^gen_t。
                model.add_constr(P_fc[uid, t] <= p_fc_nom * u_fc[uid, t], name=f"h2_fc_max_{uid}_{t}")
	                # Word 二（5）“制氢与发电互斥约束”：u^el_t+u^gen_t<=1；两个状态均为 0 时系统待机。
                model.add_constr(u_el[uid, t] + u_fc[uid, t] <= 1, name=f"h2_mutex_{uid}_{t}")
	                # 工程实现约束：u^el_t<=available_t，外部可用状态为 0 时禁止电解制氢；该时序输入不属于 Word 二（1）的额定功率公式。
                model.add_constr(u_el[uid, t] <= available_t[t], name=f"h2_el_available_{uid}_{t}")
	                # 工程实现约束：u^gen_t<=available_t，外部可用状态为 0 时禁止燃料电池发电；该时序输入不属于 Word 二（2）的额定功率公式。
                model.add_constr(u_fc[uid, t] <= available_t[t], name=f"h2_fc_available_{uid}_{t}")
                
	                # Word 二（1）“电解槽制氢模型”：m^prod_t=P^el_t*eta^el*dt/LHV_H2；JSON 已将 eta^el/LHV_H2 折算为 kg/万kWh，故代码写为 m^prod_t=P^el_t*eta_el*dt。
                h2_produced = P_el[uid, t] * eta_el * dt
	                # Word 二（2）“氢气发电模型”：m^cons_t=P^gen_t*dt/(eta^gen*LHV_H2)；JSON 已将 eta^gen*LHV_H2 折算为 kWh/kg，代码乘 10000 将万kWh换算为 kWh。
                h2_consumed = P_fc[uid, t] * dt * 10000 / eta_fc
                if t == 0:
	                    # Word 二（3）“储氢质量平衡约束”：M_t=(1-loss)M_{t-1}+m^prod_t-m^cons_t；首时段以 M_initial 代替 M_{t-1}。
                    model.add_constr(H2[uid, t] == H2_initial[(uid,)] * (1 - st["tank_self_discharge_per_h"]) + h2_produced - h2_consumed, name=f"h2_bal_init_{uid}_{t}")
                else:
	                    # Word 二（3）“储氢质量平衡约束”：M_t=(1-loss)M_{t-1}+m^prod_t-m^cons_t。
                    model.add_constr(H2[uid, t] == H2[uid, t-1] * (1 - st["tank_self_discharge_per_h"]) + h2_produced - h2_consumed, name=f"h2_bal_{uid}_{t}")
                if t == T - 1:
	                    # Word 二（6）“初始及周期末储氢量约束”：M_T=M_initial；M_initial 为求解器确定的初始储氢质量决策变量。
                    model.add_constr(H2[uid, t] == H2_initial[(uid,)], name=f"h2_bal_final_{uid}_{t}")
                
	                # Word 二（4）“储氢容量上下限约束”下限：SOT_min*M^rated<=M_t。
                model.add_constr(H2[uid, t] >= h2_min, name=f"h2_sot_min_{uid}_{t}")
	                # Word 二（4）“储氢容量上下限约束”上限：M_t<=SOT_max*M^rated。
                model.add_constr(H2[uid, t] <= h2_max, name=f"h2_sot_max_{uid}_{t}")

	                # Word 三（3）“关键设备寿命更换成本”电解槽项：C_el,rep=C_el,replacement*sum_t(P^el_t*dt)/E_el,life；代码按时段累加。
                total_cost = total_cost + P_el[uid, t] * dt / st["electrolyzer_life_wan_kwh"] * st["electrolyzer_replacement_cost_wan_yuan"]
	                # Word 三（3）“关键设备寿命更换成本”发电设备项：C_gen,rep=C_gen,replacement*sum_t(P^gen_t*dt)/E_gen,life；代码按时段累加。
                total_cost = total_cost + P_fc[uid, t] * dt / st["fuelcell_life_wan_kwh"] * st["fuelcell_replacement_cost_wan_yuan"]

    # ==================== 4. Word“压缩空气储能运行模型” ====================
    caes_units = zone_data.get("caes", {}).get("units", [])
    if caes_units:
        uids = [u["uid"] for u in caes_units]
	        # Word 二（1）（3）：P_caes_c[uid,t] 对应 P^caes,comp_{p,r,i,t}，表示压缩机充电功率。
        P_c = model.add_var("P_caes_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（1）（4）：P_caes_d[uid,t] 对应 P^caes,exp_{p,r,i,t}，表示膨胀机发电功率。
        P_d = model.add_var("P_caes_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（1）（2）：E_caes[uid,t] 对应 E^caes_{p,r,i,t}，表示时段末等效储能量。
        E = model.add_var("E_caes", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=float('inf'), vtype='C')
	        # Word 二（3）（5）：u_caes_c[uid,t] 对应 u^caes,comp_{p,r,i,t}，1 表示压缩机运行。
        u_c = model.add_var("u_caes_c", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（4）（5）：u_caes_d[uid,t] 对应 u^caes,exp_{p,r,i,t}，1 表示膨胀发电设备运行。
        u_d = model.add_var("u_caes_d", index_set=[(uid, t) for uid in uids for t in range(T)], lb=0.0, ub=1.0, vtype='B')
	        # Word 二（6）：E_caes_initial[uid] 对应 E^caes,initial_i；JSON 不提供初始 SOC，由求解器在 SOC 上下限内确定。
        E_initial = model.add_var("E_caes_initial", index_set=uids, lb=0.0, ub=float('inf'), vtype='C')

        for unit in caes_units:
            uid = unit["uid"]
            p_nom = unit["power_wan_kw"]
            e_nom = unit["energy_wan_kwh"]
            st = unit["static"]
            e_min = e_nom * st["soc_min"]
            e_max = e_nom * st["soc_max"]

	            # Word 二（2）（6）“储能量上下限/初始及周期末储能量约束”：SOC_min*E^rated<=E_initial<=SOC_max*E^rated；初始 SOC 缺失时由模型联合优化。
            model.add_constr(E_initial[(uid,)] >= e_min, name=f"caes_initial_min_{uid}")
            model.add_constr(E_initial[(uid,)] <= e_max, name=f"caes_initial_max_{uid}")
            
	            # Word 三（1）“固定运行维护成本”；当前 JSON 以共享功率 power_wan_kw 表示充、放额定功率，代码采用 C_fom=c_power*P_rated+c_energy*E_rated。
            total_cost = total_cost + st["om_power_wan_yuan_per_wan_kw_year"] * p_nom + st["om_energy_wan_yuan_per_wan_kwh_year"] * e_nom

            for t in range(T):
	                # Word 二（3）“压缩机充电功率约束”：0<=P^comp_t<=P^comp,rated*u^comp_t；当前 P^comp,rated 取共享字段 power_wan_kw。
                model.add_constr(P_c[uid, t] <= p_nom * u_c[uid, t], name=f"caes_ch_max_{uid}_{t}")
	                # Word 二（4）“膨胀机放电功率约束”：0<=P^exp_t<=P^exp,rated*u^exp_t；当前 P^exp,rated 取共享字段 power_wan_kw。
                model.add_constr(P_d[uid, t] <= p_nom * u_d[uid, t], name=f"caes_dis_max_{uid}_{t}")
	                # Word 二（5）“充放电互斥约束”：u^comp_t+u^exp_t<=1；两个状态均为 0 时设备待机。
                model.add_constr(u_c[uid, t] + u_d[uid, t] <= 1, name=f"caes_mutex_{uid}_{t}")
                
                if t == 0:
	                    # Word 二（1）“压缩空气储能量平衡约束”：E_t=(1-loss)E_{t-1}+eta_c*P^comp_t*dt-P^exp_t*dt/eta_d；当前无损耗字段，取 loss=0，并以 E_initial 代替 E_{t-1}。
                    model.add_constr(E[uid, t] == E_initial[(uid,)] + P_c[uid, t] * st["eta_charge"] * dt - P_d[uid, t] / st["eta_discharge"] * dt, name=f"caes_soc_init_{uid}_{t}")
                else:
	                    # Word 二（1）“压缩空气储能量平衡约束”：E_t=(1-loss)E_{t-1}+eta_c*P^comp_t*dt-P^exp_t*dt/eta_d；当前无损耗字段，取 loss=0。
                    model.add_constr(E[uid, t] == E[uid, t-1] + P_c[uid, t] * st["eta_charge"] * dt - P_d[uid, t] / st["eta_discharge"] * dt, name=f"caes_soc_bal_{uid}_{t}")
                if t == T - 1:
	                    # Word 二（6）“初始及周期末储能量约束”：E_T=E_initial；E_initial 为求解器确定的初始储能量决策变量。
                    model.add_constr(E[uid, t] == E_initial[(uid,)], name=f"caes_soc_final_{uid}_{t}")
                    
	                # Word 二（2）“储能量上下限约束”下限：SOC_min*E^rated<=E_t。
                model.add_constr(E[uid, t] >= e_min, name=f"caes_soc_min_{uid}_{t}")
	                # Word 二（2）“储能量上下限约束”上限：E_t<=SOC_max*E^rated。
                model.add_constr(E[uid, t] <= e_max, name=f"caes_soc_max_{uid}_{t}")
                
	                # Word 三（2）“变动运行维护成本”：C_vom=sum_t(c_comp,vom*P^comp_t+c_exp,vom*P^exp_t)*dt；代码按时段累加。
                total_cost = total_cost + P_c[uid, t] * dt * st["vom_charge_wan_yuan_per_wan_kwh"] + P_d[uid, t] * dt * st["vom_discharge_wan_yuan_per_wan_kwh"]
	                # Word 三（3）“补燃燃料成本”：C_fuel=sum_t(c_fuel*q_fuel*P^exp_t*dt)；绝热式机组可通过 fuel_consumption=0 使该项为 0。
                total_cost = total_cost + P_d[uid, t] * dt * st["fuel_consumption_per_wan_kwh"] * st["fuel_price_wan_yuan_per_unit"]

    # Word 各储能模型“三、总成本计算”：返回四类储能固定运维、变动运维、老化/更换及燃料成本之和，供系统总目标函数汇总。
    return total_cost