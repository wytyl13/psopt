# src/psopt/solution/reporter.py
"""
报表生成模块。
负责把求解结果汇总为成本、碳排放、新能源利用率等核心指标，并导出为 Excel；
以及逐小时电力平衡表（格式对齐 doc/电力平衡表.xlsx 模板）。
"""

import datetime
import math
import os
from typing import Any, Dict
import pandas as pd
import logging

from ..data.reserve import group_reserve_zones, reserve_demands

logger = logging.getLogger(__name__)

# 电力平衡表列序（2026-12-18 起改 scps 的 34 列，列名、列序同 scps solution/balance.py::CSV_COLUMNS，见 DECISIONS 同日条：
# 首列「日期」改 hour、备用 4 列改 热备用需求/热备用/冷备用 3 列、弃风/弃光不含友好站、表尾加 新能源友好电站弃电/净负荷。
# 下面是此前 33 列版的由来。33 列，2026-11-12 版：热备用改余额始口径、储能拆三列、表尾加弃风/弃光/弃水、
# 一体化改名新能源友好电站，冻结约定变更见 DECISIONS 同日条；更早 28 列模板口径见 DECISIONS 2026-11-07/11-12。
# 2026-11-16 列序调整：光热→水电可调前、压缩空气储能→抽水蓄能前、氢储能→抽水蓄能后，见 DECISIONS 同日条；
# 2026-12-18 删「旋转备用」，备用 3 列换热备盈余/热备缺口/冷备盈余/冷备缺口 4 列，列数仍 33，见 DECISIONS 同日条）
BALANCE_HEADERS = [
    "hour", "核电", "煤电最小技术出力", "生物质最小技术出力", "气电最小技术出力",
    "水电强迫", "煤电可调", "生物质可调", "气电可调", "启停调峰气电",
    "新能源友好电站", "光热", "水电可调", "风电", "光伏",
    "电力不足", "压缩空气储能", "抽水蓄能", "氢储能", "电化学储能",
    "发电曲线", "修正后负荷曲线", "需求响应", "送电曲线", "本地负荷",
    "热备用需求", "热备用", "冷备用", "电力盈亏",
    "弃风", "弃光", "弃水", "新能源友好电站弃电", "净负荷",
]
# 火电逐时表、储能逐时表的列（2026-12-18 起同 scps，PLAN P8.2；scps 储能表 22 列里 psopt 有数据的只有这 6 列）
THERMAL_HEADERS = ["hour", "出力", "开机标记"]
STORAGE_HEADERS = ["hour", "充电功率", "放电功率", "期初储量", "期末储量", "期末SOC"]
# 逐台储能：段名、充电变量、放电变量、期初储量变量（None = 电池的 E_bat 自带期初边界）、期末储量变量
_STORAGE_VARS = (
    ("battery", "P_bat_c", "P_bat_d", None, "E_bat"),
    ("caes", "P_caes_c", "P_caes_d", "E_caes_initial", "E_caes"),
    ("pumped_hydro", "P_ps_p", "P_ps_g", "E_ps_initial", "E_ps"),
    ("hydrogen", "P_h2_el", "P_h2_fc", "H2_initial", "H2_tank"),
)
_TIE_TOL = 1e-5  # 控制时刻并列判断的容差（万kW），同 scps solution/extractor.py


class Reporter:
    """结果汇总与报表生成器。"""

    def __init__(self, solution: Dict[str, Any], data: Dict[str, Any]):
        self.sol = solution
        self.data = data
        self.T = data["system"]["periods"]
        self.dt = data["system"]["timestep_h"]


    def build_balance_table(self) -> Dict[str, Any]:
        """组装逐小时电力平衡表（BALANCE_HEADERS 列序，冻结约定见 DECISIONS 2026-11-07）。

        Returns:
            dict: {"headers": 列名列表, "rows": 行数组列表（每行按列序，长度 T）}。
        """
        sol = self.sol
        T = self.T

        def g(name: str) -> dict:
            """取变量组取值字典；组不存在（模块未建/无设备）返回空字典，物理上即 0。"""
            return sol.get(name, {})

        # 1. 累加器：除日期外每列一条 T 长度序列（热备用有/冷备用有/热备需求/冷备需求为中间量，不进表）
        col = {name: [0.0] * T for name in BALANCE_HEADERS if name != "hour"}
        col["热备用有"] = [0.0] * T
        col["冷备用有"] = [0.0] * T
        col["热备需求"] = [0.0] * T
        col["冷备需求"] = [0.0] * T

        # 2. 逐分区累加电源出力与负荷（可调 = P − min(P, P_min·u)，与各模型约束同式）
        year = self.data["system"]["year"]
        is_heating = self.data["system"]["timeseries"]["is_heating_t"]  # 年度日历，长度可大于 T
        zone_ids = {z["zone_id"] for z in self.data.get("zones", [])}

        for zone in self.data.get("zones", []):
            for t in range(T):
                h = is_heating[t]

                for unit in zone.get("coal", {}).get("units", []):
                    uid, st = unit["uid"], unit["static"]
                    p_min = unit["p_nom_wan_kw"] * (h * st["p_min_ratio_heating"]
                                                    + (1 - h) * st["p_min_ratio_nonheating"])
                    u = g("u_coal").get((uid, t), 0.0)
                    # min(P, Pmin·u) 截断防数值毛刺（MATLAB 口径，2026-11-12 改，原直取 Pmin·u）
                    p_min_eff = min(g("P_coal").get((uid, t), 0.0), p_min * u)
                    col["煤电最小技术出力"][t] += p_min_eff
                    col["煤电可调"][t] += g("P_coal").get((uid, t), 0.0) - p_min_eff

                for unit in zone.get("biomass", {}).get("units", []):
                    uid, st = unit["uid"], unit["static"]
                    p_min = unit["p_nom_wan_kw"] * (h * st["p_min_ratio_heating"]
                                                    + (1 - h) * st["p_min_ratio_nonheating"])
                    u = g("u_bio").get((uid, t), 0.0)
                    # min(P, Pmin·u) 截断防数值毛刺（同煤电、MATLAB 口径，2026-12-18 改，原直取 Pmin·u）
                    p_min_eff = min(g("P_bio").get((uid, t), 0.0), p_min * u)
                    col["生物质最小技术出力"][t] += p_min_eff
                    col["生物质可调"][t] += g("P_bio").get((uid, t), 0.0) - p_min_eff

                for unit in zone.get("gas", {}).get("units", []):
                    uid, st = unit["uid"], unit["static"]
                    if not st.get("heating_unit"):  # 非供暖机组归启停调峰列（MATLAB isHeatingUnit_gas 口径，2026-11-12 改，原 mode 判据与洋浦 heat_run 强制开机矛盾）
                        col["启停调峰气电"][t] += g("P_gas").get((uid, t), 0.0)
                        continue
                    p_min = unit["p_nom_wan_kw"] * (h * st["p_min_ratio_heating"]
                                                    + (1 - h) * st["p_min_ratio_nonheating"])
                    u = g("u_gas").get((uid, t), 0.0)
                    # min(P, Pmin·u) 截断防数值毛刺（同煤电、MATLAB 口径，2026-12-18 改，原直取 Pmin·u）
                    p_min_eff = min(g("P_gas").get((uid, t), 0.0), p_min * u)
                    col["气电最小技术出力"][t] += p_min_eff
                    col["气电可调"][t] += g("P_gas").get((uid, t), 0.0) - p_min_eff

                for unit in zone.get("nuclear", {}).get("units", []):
                    col["核电"][t] += g("P_nuc").get((unit["uid"], t), 0.0)

                for unit in zone.get("hydro", {}).get("units", []):
                    uid = unit["uid"]
                    # 全机型计强迫出力并 min(P, forced) 截断（MATLAB hydForced 口径，2026-11-12 改：
                    # 原仅 ror 型而数据 0 台 ror → 恒 0，小水电/牛路岭 forced 混进可调列）
                    p_hyd = g("P_hydro").get((uid, t), 0.0)
                    forced = min(p_hyd, unit["timeseries"]["forced_output_wan_kw_t"][t])
                    col["水电强迫"][t] += forced
                    col["水电可调"][t] += p_hyd - forced

                for seg, var in (("wind", "P_wind_act"), ("pv", "P_pv_act")):
                    for farm in zone.get(seg, {}).get("farms", []):
                        col["风电" if seg == "wind" else "光伏"][t] += g(var).get((farm["uid"], t), 0.0)

                for unit in zone.get("csp", {}).get("units", []):
                    col["光热"][t] += g("P_csp").get((unit["uid"], t), 0.0)

                for st_ in zone.get("re_integrated", {}).get("stations", []):
                    col["新能源友好电站"][t] += g("P_fr_out").get((st_["uid"], t), 0.0)

                for unit in zone.get("pumped_hydro", {}).get("units", []):
                    uid = unit["uid"]
                    col["抽水蓄能"][t] += (g("P_ps_g").get((uid, t), 0.0)
                                           - g("P_ps_p").get((uid, t), 0.0))

                for uid in [u["uid"] for u in zone.get("battery", {}).get("units", [])]:
                    col["电化学储能"][t] += (g("P_bat_d").get((uid, t), 0.0)
                                             - g("P_bat_c").get((uid, t), 0.0))
                for uid in [u["uid"] for u in zone.get("hydrogen", {}).get("units", [])]:
                    col["氢储能"][t] += (g("P_h2_fc").get((uid, t), 0.0)
                                         - g("P_h2_el").get((uid, t), 0.0))
                for uid in [u["uid"] for u in zone.get("caes", {}).get("units", [])]:
                    col["压缩空气储能"][t] += (g("P_caes_d").get((uid, t), 0.0)
                                                - g("P_caes_c").get((uid, t), 0.0))

                zone_id = zone["zone_id"]
                col["电力不足"][t] -= g("P_shed").get((zone_id, t), 0.0)  # 缺口记负（模板/MATLAB 口径，2026-11-12 改），电力盈亏随之
                col["修正后负荷曲线"][t] += g("actual_load").get((zone_id, t), 0.0)
                col["本地负荷"][t] += zone["load"]["timeseries"]["p_load_wan_kw_t"][t]

                for uid in [c["uid"] for c in zone.get("demand_response", {}).get("companies", [])]:
                    col["需求响应"][t] += g("P_dr_cut").get((uid, t), 0.0)

        # 3. 送电曲线（送出为正 = −净受入：既定跨省计划 + 省间互济 F_inter 按本省是 from/to 定号）
        for sch in self.data.get("inter_zonal", {}).get("inter_provincial_schedule", {}).get("schedules", []):
            if sch.get("from_zone") in zone_ids or sch.get("to_zone") in zone_ids:
                for t in range(T):
                    col["送电曲线"][t] -= sch["power_wan_kw_t"][t]
        for ch in self.data.get("inter_zonal", {}).get("inter_provincial_channels", []):
            f_inter = g("F_inter")
            for t in range(T):
                f = f_inter.get((ch["name"], t), 0.0)
                col["送电曲线"][t] += f if ch.get("from_zone") in zone_ids else -f

        # 4. 备用可用容量（热备用此处先累加合计，派生步拆成盈余、缺口，同 system.py HOT_RESERVE_SOURCES 四类）。
        #    煤电、气电按对方 plot_hainan_results.m 可用容量口径（2026-12-18 改，原取解里的安排值，求解器够需求就不再多安排）：
        #    热 = max(最大出力×开机 − 出力, 0)，冷 = 最大出力×min(1 − 开机, 1 − 检修)；
        #    库容水电、氢储能仍取解里的安排值（模型里是等式、下界，安排值等于可用容量）
        for zone in self.data.get("zones", []):
            for t in range(T):
                h = is_heating[t]
                for seg, p_var, u_var, m_var in (("coal", "P_coal", "u_coal", "m_coal"),
                                                 ("gas", "P_gas", "u_gas", None)):  # 气电检修是输入曲线
                    for unit in zone.get(seg, {}).get("units", []):
                        uid, st = unit["uid"], unit["static"]
                        p_max = unit["p_nom_wan_kw"] * (1 - (h * st["p_max_derate_ratio_heating"]
                                                             + (1 - h) * st["p_max_derate_ratio_nonheating"]))
                        u = g(u_var).get((uid, t), 0.0)
                        m = (g(m_var).get((uid, t), 0.0) if m_var else unit["timeseries"]["maintenance_t"][t])
                        col["热备用有"][t] += max(p_max * u - g(p_var).get((uid, t), 0.0), 0.0)
                        col["冷备用有"][t] += p_max * min(1 - u, 1 - m)
                for var in ("R_hydro", "R_h2_hot"):
                    col["热备用有"][t] += sum(v for key, v in g(var).items() if key[1] == t)

        # 备用需求（不进表）：同 system.py 周峰值自算口径（reserve.py 周一对齐自然周，比例 × 周峰）
        reserve_zones = [z for z in self.data.get("zones", []) if "reserve_requirement" in z]
        for area_zones in group_reserve_zones(reserve_zones).values():
            for t, hot_required, cold_required in reserve_demands(self.data["system"], area_zones):
                col["热备需求"][t] += hot_required
                col["冷备需求"][t] += cold_required

        # 4.5 弃电四列（2026-12-18 改同 scps）：弃风/弃光只算风电场、光伏电站，友好站站内弃电单列；
        # 弃水按调节周期电量均摊到逐时功率（E_hydro_curt/（周期小时数×dt），MATLAB plot L609-616 同式，仅库容式机组有该变量组）
        for t in range(T):
            col["弃风"][t] = sum(v for key, v in g("P_wind_curt").items() if key[1] == t)
            col["弃光"][t] = sum(v for key, v in g("P_pv_curt").items() if key[1] == t)
            col["新能源友好电站弃电"][t] = (sum(v for key, v in g("P_fr_wind_curt").items() if key[1] == t)
                                          + sum(v for key, v in g("P_fr_pv_curt").items() if key[1] == t))
        for zone in self.data.get("zones", []):
            for unit in zone.get("hydro", {}).get("units", []):
                e_curt = g(f"E_hydro_curt_{unit['uid']}")
                if not e_curt:
                    continue
                for s, hours in enumerate(self._hydro_periods(unit["static"]["regulation_period"])):
                    e = e_curt.get((unit["uid"], s))
                    if not e:
                        continue
                    share = e / (len(hours) * self.dt)
                    for ht in hours:
                        col["弃水"][ht] += share

        # 5. 派生列 + 日期，按列序组装
        rows = []
        t0 = datetime.datetime(year, 1, 1)
        for t in range(T):
            gen = (col["核电"][t] + col["煤电最小技术出力"][t] + col["煤电可调"][t]
                   + col["生物质最小技术出力"][t] + col["生物质可调"][t]
                   + col["气电最小技术出力"][t] + col["气电可调"][t] + col["启停调峰气电"][t]
                   + col["新能源友好电站"][t] + col["水电强迫"][t] + col["水电可调"][t]
                   + col["风电"][t] + col["光伏"][t] + col["光热"][t])
            # 备用 3 列（2026-12-18 改同 scps）：热备用需求 = 热备需求，热备用 = 热备用有，冷备用 = 冷备用有；
            # 电力盈亏 = 热备盈余 + 冷备盈余 − 热备缺口 − 冷备缺口 + 电力不足（电力不足记负，直接相加），
            # 盈余、缺口 = 备用与需求之差取正部，不单列（算式同对方 plot_hainan_results.m「电力盈亏逐小时」，2026-12-18 上午定）
            hot_net = col["热备用有"][t] - col["热备需求"][t]
            cold_net = col["冷备用有"][t] - col["冷备需求"][t]
            row = dict.fromkeys(BALANCE_HEADERS)
            d = t0 + datetime.timedelta(hours=t * self.dt)
            row["hour"] = f"{d.month}/{d.day} {d.hour}"
            for name, vals in col.items():
                row[name] = vals[t]
            row["发电曲线"] = gen
            row["热备用需求"], row["热备用"], row["冷备用"] = col["热备需求"][t], col["热备用有"][t], col["冷备用有"][t]
            row["电力盈亏"] = (max(hot_net, 0.0) + max(cold_net, 0.0) - max(-hot_net, 0.0) - max(-cold_net, 0.0)
                               + col["电力不足"][t])
            row["净负荷"] = -col["电力不足"][t]  # scps 的余荷算到最后就是没满足的负荷
            rows.append(row)

        return {"headers": list(BALANCE_HEADERS),
                "rows": [[r[h] for h in BALANCE_HEADERS] for r in rows]}

    def build_overhaul(self) -> list:
        """组装煤电检修计划（列集同 scps overhaul_plan.csv，冻结约定见 DECISIONS 2026-11-24）。

        按煤电数据序逐台取解 m_coal>0.5 的连续段，每段一行；无检修段的机组不出行。
        只返回完整工期段（段长 = ceil(24×maintenance_day)，与 coal.py L 同式）：短算例无年度义务、
        m/v 不进目标，窗尾本就停机的机组 v_mt=1 是零成本的另一组最优解，被窗末截断的段不出行。
        psopt 煤电检修时点全为内部决策，source 恒 "optimized"。
        # ponytail: 部分年时域 allowed[-1] < T < allowed[-1]+L 时被强制的真检修越出窗末，该段也不出行；全年时域不出现

        Returns:
            list: 每行 dict，键 uid / p_nom_wan_kw / start_week / end_week /
                start_hour / end_hour / days / source（区间 [start_hour, end_hour+1)，
                周号按 168h 整除，算式同 scps solution/extractor.py::_overhaul_plan_df）。
        """
        m = self.sol.get("m_coal", {})
        rows = []
        for zone in self.data.get("zones", []):
            for unit in zone.get("coal", {}).get("units", []):
                uid = unit["uid"]
                L = math.ceil(24 * unit["static"]["maintenance_day"])
                start = None
                for t in range(self.T + 1):  # 末尾补一个False收口末段
                    on = t < self.T and m.get((uid, t), 0.0) > 0.5
                    if on and start is None:
                        start = t
                    elif not on and start is not None:
                        if t - start == L:  # 整数比较；被窗末截断的段不出行
                            rows.append({
                                "uid": uid,
                                "p_nom_wan_kw": unit["p_nom_wan_kw"],
                                "start_week": start // 168,
                                "end_week": (t - 1) // 168,
                                "start_hour": start,
                                "end_hour": t - 1,
                                "days": (t - start) / 24,
                                "source": "optimized",
                            })
                        start = None
        return rows

    def build_thermal(self) -> Dict[str, Any]:
        """组装火电逐台逐时表（结构同 scps solution/extractor.py::thermal_plans）。

        Returns:
            dict: {uid: {"headers": [hour, 出力, 开机标记], "rows": 每小时一行}}；机组顺序同输入（煤电、气电、生物质），
                hour 是从 0 起的小时序号，开机标记 = 开机变量四舍五入取整（0 / 1）。
        """
        sol = self.sol
        out = {}
        for zone in self.data.get("zones", []):
            for seg, p_var, u_var in (("coal", "P_coal", "u_coal"), ("gas", "P_gas", "u_gas"),
                                      ("biomass", "P_bio", "u_bio")):
                for unit in zone.get(seg, {}).get("units", []):
                    uid = unit["uid"]
                    out[uid] = {"headers": list(THERMAL_HEADERS),
                                "rows": [[t, sol[p_var][uid, t], int(round(sol[u_var][uid, t]))] for t in range(self.T)]}
        return out

    def build_storage(self) -> list:
        """组装储能逐台逐时表（每台一项，结构同 scps 的 storage_plan 合并 storage_meta）。

        Returns:
            list: 每台 {"uid", "headers", "rows", "energy_wan_kwh", "energy_min_wan_kwh", "energy_max_wan_kwh"}，
                后三个是电量容量、储量下限、储量上限（万kWh），期末SOC = 期末储量 ÷ 电量容量；台序见 _storage_units。
        """
        return [{"uid": s["uid"], "headers": list(STORAGE_HEADERS),
                 "rows": [[t, c, d, b, e, e / s["cap"]] for t, c, d, b, e in
                          zip(range(self.T), s["c"], s["d"], s["begin"], s["end"])],
                 "energy_wan_kwh": s["cap"], "energy_min_wan_kwh": s["lo"], "energy_max_wan_kwh": s["hi"]}
                for s in self._storage_units()]

    def _storage_units(self) -> list:
        """逐台储能的逐时数据（储能逐时表、控制时刻表共用）。

        氢储能模型里储量按 kg 记，除以 k（每放 1 万kWh 耗氢 1e4 ÷ 发电效率 kg，同 scps models/hydrogen.py）换算成万kWh。

        Returns:
            list: 每台一个 dict：uid；c 充电功率、d 放电功率（万kW）；begin 期初储量、end 期末储量、cap 电量容量、
                lo 储量下限、hi 储量上限（万kWh）；pdis 放电功率（万kW）；avail 可用标记 0 / 1（None = 恒可用）。
                台序：电化学、压缩空气、抽水蓄能、氢，各段内同输入。
        """
        sol, T, out = self.sol, self.T, []
        for zone in self.data.get("zones", []):
            for seg, c_var, d_var, init_var, e_var in _STORAGE_VARS:
                for unit in zone.get(seg, {}).get("units", []):
                    uid, st = unit["uid"], unit["static"]
                    if seg == "hydrogen":
                        k, cap = 1e4 / st["fuelcell_efficiency_kwh_per_kg"], st["tank_capacity_kg"]
                        lo, hi, pdis = cap * st["tank_sot_min"], cap * st["tank_sot_max"], st["fuelcell_power_wan_kw"]
                        avail = unit["timeseries"]["available_t"]
                    else:
                        k, cap = 1.0, unit["energy_wan_kwh"]
                        lo, hi = cap * st["soc_min"], cap * st["soc_max"]
                        pdis = unit["p_nom_wan_kw"] if seg == "pumped_hydro" else unit["power_wan_kw"]
                        avail = [1 - m for m in unit["timeseries"]["maintenance_t"]] if seg == "pumped_hydro" else None
                    if init_var is None:  # 电池：E_bat 含期初边界，时段 t 的期初、期末就是边界 t、t+1
                        begin = [sol[e_var][uid, t] for t in range(T)]
                        end = [sol[e_var][uid, t + 1] for t in range(T)]
                    else:  # 其余三类：期初储量是单独变量，时段 t 的期初 = 上一时段的期末
                        begin = [sol[init_var][(uid,)] if t == 0 else sol[e_var][uid, t - 1] for t in range(T)]
                        end = [sol[e_var][uid, t] for t in range(T)]
                    out.append({"uid": uid, "c": [sol[c_var][uid, t] for t in range(T)],
                                "d": [sol[d_var][uid, t] for t in range(T)],
                                "begin": [v / k for v in begin], "end": [v / k for v in end],
                                "cap": cap / k, "lo": lo / k, "hi": hi / k, "pdis": pdis, "avail": avail})
        return out

    def build_control_moment(self, balance: Dict[str, Any]) -> Dict[str, Any]:
        """组装控制时刻表：电力盈亏最小的小时和这一小时的各项数（选法、算式照 scps solution/extractor.py::control_moment）。

        控制时刻：电力盈亏最小；并列时依次取缺电、热备缺口 + 冷备缺口、本地负荷、储能放电最大，最后取最早的小时。
        备用的盈余、缺口 = 备用 − 需求 的正部、负部（冷备需求同 build_balance_table 的算法）。
        电力供应充裕度 =（有效顶峰能力 + 用户侧调节能力）÷ 控制时刻负荷；有效顶峰能力：水电取预想出力；
        核电、煤电、气电、生物质取扣检修、受阻后的可用容量；风电、光伏、光热、储能、友好电站配储见代码。

        Args:
            balance (dict): build_balance_table 的返回值。

        Returns:
            dict: 键同 scps：控制时刻（写法同平衡表首列）、全社会最大负荷、控制时刻负荷、负荷率（0～1）、
                用户侧调节能力、电力供应充裕度、电力盈亏、缺电、热备缺口、冷备缺口、热备盈余、冷备盈余；
                最大负荷、控制时刻负荷为 0 时负荷率、充裕度分别是 None。
        """
        sol, T = self.sol, self.T
        H = balance["headers"]
        col = {name: [r[H.index(name)] for r in balance["rows"]]
               for name in ("电力盈亏", "电力不足", "热备用需求", "热备用", "冷备用", "本地负荷")}
        zones = self.data.get("zones", [])
        cold_need = [0.0] * T
        for area_zones in group_reserve_zones([z for z in zones if "reserve_requirement" in z]).values():
            for t, _, cold_required in reserve_demands(self.data["system"], area_zones):
                cold_need[t] += cold_required
        pos = lambda xs: [max(v, 0.0) for v in xs]  # noqa: E731
        hot_net = [n - s for n, s in zip(col["热备用需求"], col["热备用"])]
        cold_net = [n - s for n, s in zip(cold_need, col["冷备用"])]
        at = {"缺电": [abs(v) for v in col["电力不足"]], "热备缺口": pos(hot_net), "冷备缺口": pos(cold_net),
              "热备盈余": pos([-v for v in hot_net]), "冷备盈余": pos([-v for v in cold_net])}  # 键序同 scps
        units = self._storage_units()
        dis = [sum(u["d"][t] for u in units) for t in range(T)]
        best = min(col["电力盈亏"])
        cand = [t for t in range(T) if col["电力盈亏"][t] <= best + _TIE_TOL]
        for key in (at["缺电"], [a + b for a, b in zip(at["热备缺口"], at["冷备缺口"])], col["本地负荷"], dis):
            best = max(key[t] for t in cand)
            cand = [t for t in cand if key[t] >= best - _TIE_TOL]
        h = min(cand)

        capacity = dr = 0.0
        heating_h = self.data["system"]["timeseries"]["is_heating_t"][h]
        for zone in zones:
            for seg, m_var, heat_key in (("coal", "m_coal", "heating_unit"), ("gas", None, "heating_unit"),
                                         ("biomass", None, "is_heating_unit")):
                for unit in zone.get(seg, {}).get("units", []):
                    st = unit["static"]
                    heat = heating_h if st[heat_key] else 0.0
                    m = sol[m_var][unit["uid"], h] if m_var else unit["timeseries"]["maintenance_t"][h]
                    capacity += unit["p_nom_wan_kw"] * (1 - (heat * st["p_max_derate_ratio_heating"]
                                                             + (1 - heat) * st["p_max_derate_ratio_nonheating"])) * (1 - m)
            for unit in zone.get("nuclear", {}).get("units", []):
                capacity += unit["p_nom_wan_kw"] * (1 - unit["timeseries"]["maintenance_t"][h])
            for unit in zone.get("hydro", {}).get("units", []):
                capacity += unit["timeseries"]["expected_output_wan_kw_t"][h]
            for seg in ("wind", "pv"):
                for farm in zone.get(seg, {}).get("farms", []):
                    capacity += farm["timeseries"]["available_t"][h]
            for unit in zone.get("csp", {}).get("units", []):
                capacity += sol["P_csp"][unit["uid"], h]
            for st_ in zone.get("re_integrated", {}).get("stations", []):
                uid, bat = st_["uid"], st_["battery"]
                e_begin = sol["E_fr_es_initial"][(uid,)] if h == 0 else sol["E_fr_es"][uid, h - 1]
                capacity += (st_["wind"]["available_t"][h] + st_["pv"]["available_t"][h]
                             + min(bat["power_wan_kw"], max(0.0, e_begin - bat["energy_wan_kwh"] * bat["soc_min"])))
            for c in zone.get("demand_response", {}).get("companies", []):
                dr += c["static"]["max_potential_wan_kw"]
        for u in units:
            capacity += min(u["pdis"], max(0.0, u["begin"][h] - u["lo"])) * (u["avail"][h] if u["avail"] else 1.0)

        load_h, max_load = col["本地负荷"][h], max(col["本地负荷"])
        return {"控制时刻": balance["rows"][h][0], "全社会最大负荷": max_load, "控制时刻负荷": load_h,
                "负荷率": None if max_load <= 0 else load_h / max_load,
                "用户侧调节能力": dr, "电力供应充裕度": None if load_h <= 0 else (capacity + dr) / load_h,
                "电力盈亏": col["电力盈亏"][h], **{k: v[h] for k, v in at.items()}}

    def _hydro_periods(self, period_type: str) -> list:
        """水电调节周期切分（与 models/hydro.py get_periods 同式，供弃水按周期均摊）。

        Args:
            period_type (str): 调节周期类型 day/week/month/season。

        Returns:
            list: 每周期含的时段下标列表。
        """
        periods, cur = {}, datetime.datetime(self.data["system"]["year"], 1, 1)
        for t in range(self.T):
            if period_type == "day":
                key = cur.date()
            elif period_type == "week":
                key = cur.date() - datetime.timedelta(days=(cur.weekday() + 1) % 7)
            elif period_type == "month":
                key = cur.year, cur.month
            elif period_type == "season":
                key = cur.year + (cur.month == 12), (cur.month % 12) // 3
            else:
                raise ValueError(f"未知的水电调节周期: {period_type}")
            periods.setdefault(key, []).append(t)
            cur += datetime.timedelta(hours=self.dt)
        return list(periods.values())
    

    def export_balance_table(self, output_path: str):
        """把平衡表写 Excel（内容同 build_balance_table）。

        Args:
            output_path (str): 输出 .xlsx 路径。

        Returns:
            None: 表格直接写入文件。
        """
        table = self.build_balance_table()
        df = pd.DataFrame(table["rows"], columns=table["headers"])
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        df.to_excel(output_path, sheet_name="电力平衡表", index=False)
        logger.info(f"电力平衡表已导出至 {output_path}")


    def compute_summary(self) -> Dict[str, float]:
        """计算系统运行的汇总指标。"""
        summary = {
            "total_co2_t": 0.0,
            "total_wind_gen_gwh": 0.0,
            "total_pv_gen_gwh": 0.0,
            "total_wind_curt_gwh": 0.0,
            "total_pv_curt_gwh": 0.0,
            "total_shed_gwh": 0.0,
        }

        # 发电量 (万千瓦时 -> 亿千瓦时，除以 10000)
        for uid, val in self.sol.get("P_wind_act", {}).items():
            summary["total_wind_gen_gwh"] += val * self.dt / 10000.0
        for uid, val in self.sol.get("P_pv_act", {}).items():
            summary["total_pv_gen_gwh"] += val * self.dt / 10000.0
        for uid, val in self.sol.get("P_wind_curt", {}).items():
            summary["total_wind_curt_gwh"] += val * self.dt / 10000.0
        for uid, val in self.sol.get("P_pv_curt", {}).items():
            summary["total_pv_curt_gwh"] += val * self.dt / 10000.0

        # 碳排放：煤电走煤耗二次曲线×吨煤排放因子（coal.py 燃料成本同式，模型内为 LP 折线近似，
        # 此处按解的 P 代入真值算）；气电按单位发电排放因子直接乘。
        # 键直接索引不兜底：原 .get(co2_factor_t_per_wan_kwh, 0.0) 煤电无此键兜底 0，排放恒 0，2026-11-10 修复
        for zone in self.data.get("zones", []):
            for unit in zone.get("coal", {}).get("units", []):
                uid, st = unit["uid"], unit["static"]
                for t in range(self.T):
                    p = self.sol.get("P_coal", {}).get((uid, t), 0.0)
                    u = self.sol.get("u_coal", {}).get((uid, t), 0.0)
                    coal_rate_t = (st["fuel_a"] * p * p + st["fuel_b"] * p + st["fuel_c"] * u) * 1e4 # 煤耗，吨标煤/h（B=aP²+bP+cu 万吨/h×1e4）
                    summary["total_co2_t"] += coal_rate_t * st["co2_factor_t_per_t_coal"] * self.dt
            for unit in zone.get("gas", {}).get("units", []):
                uid = unit["uid"]
                factor = unit["static"]["co2_factor_t_per_wan_kwh"]
                for t in range(self.T):
                    val = self.sol.get("P_gas", {}).get((uid, t), 0.0)
                    summary["total_co2_t"] += val * self.dt * factor

        # 失负荷
        for key, val in self.sol.get("P_shed", {}).items():
            summary["total_shed_gwh"] += val * self.dt / 10000.0

        return summary


    def export_to_excel(self, output_path: str):
        """导出报表到 Excel。"""
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        summary = self.compute_summary()
        df_summary = pd.DataFrame([summary])

        # 各机组出力时序（以煤电为例）
        df_coal = self._dict_to_df("P_coal", ["uid", "t"])

        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            df_summary.to_excel(writer, sheet_name="Summary", index=False)
            if not df_coal.empty:
                df_coal.to_excel(writer, sheet_name="Coal_Generation")

        logger.info(f"报表已导出至 {output_path}")


    def _dict_to_df(self, var_name: str, index_names: list) -> pd.DataFrame:
        """把多维变量字典转成 DataFrame，便于写 Excel。"""
        var_dict = self.sol.get(var_name, {})
        if not var_dict:
            return pd.DataFrame()

        records = []
        for key, val in var_dict.items():
            row = dict(zip(index_names, key))
            row[var_name] = val
            records.append(row)
        return pd.DataFrame(records)
