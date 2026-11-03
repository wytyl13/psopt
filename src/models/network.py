# src/psopt/models/network.py
"""
拓扑网络与功率平衡模块。
对应 PDF 2.5 与 2.7.1 节。
包含：分区级别的功率平衡方程、省内/省间互联通道约束。
"""
from ..core.model import Model
from ..core.expr import Expr

def build_network(model: Model, zone_data: dict, sys_data: dict, all_zones_data: dict):
    """
    构建功率平衡约束。
    注意：此处没有返回成本表达式，因为网络层不产生直接成本。
    """
    T = sys_data["system"]["periods"]
    zone_id = zone_data["zone_id"]

    # ==================== 1. 汇总发电侧与储能净出力 ====================
    # 此处通过字典获取各模块创建的变量。假定变量名称与 build 时一致。
    
    # 为了代码健壮性，我们按类型逐个累加。若该类型不存在，跳过。
    gen_expr = {t: 0.0 for t in range(T)}
    
    # 煤电
    for unit in zone_data.get("coal", {}).get("units", []):
        P = model.get_var("P_coal")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P[unit["uid"], t]
            
    # 气电
    for unit in zone_data.get("gas", {}).get("units", []):
        P = model.get_var("P_gas")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P[unit["uid"], t]
            
    # 核电
    for unit in zone_data.get("nuclear", {}).get("units", []):
        P = model.get_var("P_nuc")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P[unit["uid"], t]
            
    # 生物质
    for unit in zone_data.get("biomass", {}).get("units", []):
        P = model.get_var("P_bio")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P[unit["uid"], t]
            
    # 水电
    for unit in zone_data.get("hydro", {}).get("units", []):
        P = model.get_var("P_hydro")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P[unit["uid"], t]
            
    # 风电与光伏 (实际出力)
    for res_type in ["wind", "pv"]:
        for farm in zone_data.get(res_type, {}).get("farms", []):
            P_act = model.get_var(f"P_{res_type}_act")
            for t in range(T):
                gen_expr[t] = gen_expr[t] + P_act[farm["uid"], t]
                
    # 光热
    for unit in zone_data.get("csp", {}).get("units", []):
        P = model.get_var("P_csp")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P[unit["uid"], t]
            
    # 新能源一体化 (净出力)
    for st_data in zone_data.get("re_integrated", {}).get("stations", []):
        P_out = model.get_var("P_fr_out")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P_out[st_data["uid"], t]

    # ==================== 2. 汇总储能净出力 (放电 - 充电) ====================
    for unit in zone_data.get("battery", {}).get("units", []):
        P_c = model.get_var("P_bat_c")
        P_d = model.get_var("P_bat_d")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P_d[unit["uid"], t] - P_c[unit["uid"], t]
            
    for unit in zone_data.get("pumped_hydro", {}).get("units", []):
        P_g = model.get_var("P_ps_g")
        P_p = model.get_var("P_ps_p")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P_g[unit["uid"], t] - P_p[unit["uid"], t]

    for unit in zone_data.get("hydrogen", {}).get("units", []):
        P_el = model.get_var("P_h2_el")
        P_fc = model.get_var("P_h2_fc")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P_fc[unit["uid"], t] - P_el[unit["uid"], t]

    for unit in zone_data.get("caes", {}).get("units", []):
        P_c = model.get_var("P_caes_c")
        P_d = model.get_var("P_caes_d")
        for t in range(T):
            gen_expr[t] = gen_expr[t] + P_d[unit["uid"], t] - P_c[unit["uid"], t]

    # ==================== 3. 跨区通道交换功率 ====================
    # 处理 inter_zonal.lines。如果是多节点，通道会提供外部电力注入或导出
    net_import = {t: 0.0 for t in range(T)}
    
    # 为了简化单节点情景，如果整个系统只有一个 zone，我们不需要内部线路。
    # 此处在多节点时会遍历 inter_zonal.lines，建立线路变量。
    inter_zonal = sys_data.get("inter_zonal", {})
    lines = inter_zonal.get("lines", [])
    
    if len(lines) > 0:
        # 如果存在线路，建立变量 (只在此函数里建一次)
        # 由于我们无法保证调用本函数的次数，这里用 try/except 避免重复创建
        try:
            P_line = model.get_var("P_line")
        except KeyError:
            line_idx = []
            for line in lines:
                line_idx.append((line["from_zone"], line["to_zone"], line["name"] if "name" in line else "line"))
            # 这里建一个通用的功率变量，正代表从 from 到 to
            P_line = model.add_var("P_line", index_set=[(from_z, to_z, t) for (from_z, to_z, name) in line_idx for t in range(T)], lb=-float('inf'), ub=float('inf'), vtype='C')
            
            for line in lines:
                from_z = line["from_zone"]
                to_z = line["to_zone"]
                name = line["name"] if "name" in line else "line"
                cap_f = line["capacity_fwd_wan_kw"]
                cap_r = line["capacity_rev_wan_kw"]
                for t in range(T):
                    model.add_constr(P_line[from_z, to_z, t] <= cap_f, name=f"line_f_max_{from_z}_{to_z}_{t}")
                    model.add_constr(P_line[from_z, to_z, t] >= -cap_r, name=f"line_r_max_{from_z}_{to_z}_{t}")
                
        # 汇总到当前分区的净受入
        for line in lines:
            from_z = line["from_zone"]
            to_z = line["to_zone"]
            name = line["name"] if "name" in line else "line"
            if to_z == zone_id:
                for t in range(T):
                    net_import[t] = net_import[t] + P_line[from_z, to_z, t]
            elif from_z == zone_id:
                for t in range(T):
                    net_import[t] = net_import[t] - P_line[from_z, to_z, t]

    # ==================== 4. 省间送受电计划曲线 (作为外生参数) ====================
    # 处理 inter_provincial_schedule。按 PDF 2.5.1，这是已知曲线。
    # 这里我们简化为：若该曲线对应本分区，直接作为净注入叠加。
    # 实际工程中可能需要在 data compiler 中提前把计划曲线分配到各分区，这里我们做最简单的匹配。
    inter_prov = inter_zonal.get("inter_provincial_schedule", {}).get("schedules", [])
    for sch in inter_prov:
        if sch.get("from_zone") == zone_id or sch.get("to_zone") == zone_id:
            power_t = sch.get("power_wan_kw_t", [])
            if len(power_t) != T:
                raise ValueError(
                    f"跨省计划曲线长度错误：通道 {sch.get('channel_id')} "
                    f"({sch.get('from_zone')} -> {sch.get('to_zone')}) "
                    f"长度 {len(power_t)}，应为 {T}"
                )
            # 简化处理：如果是从本区往外送 (to_zone 是外部)，视为负注入
            sign = 1 if sch["from_zone"] != zone_id else -1
            for t in range(T):
                net_import[t] = net_import[t] + sign * power_t[t]

    # ==================== 5. 最终功率平衡 ====================
    # 获取实际负荷变量 (含需求响应削减，由 load.py 生成)
    actual_load = model.get_var("actual_load")
    P_shed = model.get_var("P_shed")
    
    for t in range(T):
        # 发电 + 储能净放电 + 线路净受入 + 失负荷 = 实际负荷
        # 注意：失负荷在这里是补足负荷的，所以放在等式左边或者右边都可以，按PDF公式左边是电源+失负荷，右边是负荷。
        model.add_constr(
            gen_expr[t] + net_import[t] + P_shed[(t,)] == actual_load[(t,)],
            name=f"power_balance_{zone_id}_{t}"
        )
