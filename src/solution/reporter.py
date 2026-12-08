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

# 电力平衡表列序（33 列，2026-11-12 版：热备用改余额始口径、储能拆三列、表尾加弃风/弃光/弃水、
# 一体化改名新能源友好电站，冻结约定变更见 DECISIONS 同日条；更早 28 列模板口径见 DECISIONS 2026-11-07/11-12。
# 2026-11-16 列序调整：光热→水电可调前、压缩空气储能→抽水蓄能前、氢储能→抽水蓄能后，见 DECISIONS 同日条）
BALANCE_HEADERS = [
    "日期", "核电", "煤电最小技术出力", "生物质最小技术出力", "气电最小技术出力",
    "水电强迫", "煤电可调", "生物质可调", "气电可调", "启停调峰气电",
    "新能源友好电站", "光热", "水电可调", "风电", "光伏",
    "电力不足", "压缩空气储能", "抽水蓄能", "氢储能", "电化学储能",
    "发电曲线", "修正后负荷曲线", "需求响应", "送电曲线", "本地负荷",
    "热备用", "旋转备用", "旋备缺口", "停备缺口", "电力盈亏",
    "弃风", "弃光", "弃水",
]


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

        # 1. 累加器：除日期外每列一条 T 长度序列（停备可用/停备需求为中间量，不进表）
        col = {name: [0.0] * T for name in BALANCE_HEADERS if name != "日期"}
        col["停备可用"] = [0.0] * T
        col["停备需求"] = [0.0] * T

        # 2. 逐分区累加电源出力与负荷（可调 = P − P_min·u，与各模型约束同式）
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
                    col["生物质最小技术出力"][t] += p_min * u
                    col["生物质可调"][t] += g("P_bio").get((uid, t), 0.0) - p_min * u

                for unit in zone.get("gas", {}).get("units", []):
                    uid, st = unit["uid"], unit["static"]
                    if not st.get("heating_unit"):  # 非供暖机组归启停调峰列（MATLAB isHeatingUnit_gas 口径，2026-11-12 改，原 mode 判据与洋浦 heat_run 强制开机矛盾）
                        col["启停调峰气电"][t] += g("P_gas").get((uid, t), 0.0)
                        continue
                    p_min = unit["p_nom_wan_kw"] * (h * st["p_min_ratio_heating"]
                                                    + (1 - h) * st["p_min_ratio_nonheating"])
                    u = g("u_gas").get((uid, t), 0.0)
                    col["气电最小技术出力"][t] += p_min * u
                    col["气电可调"][t] += g("P_gas").get((uid, t), 0.0) - p_min * u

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

        # 4. 备用三列（热备用此处先累加七源供给合计，派生步换算余额始口径，同 system.py HOT_RESERVE_SOURCES）
        for t in range(T):
            for var, dst in (("R_hot_coal", "热备用"), ("R_hot_gas", "热备用"),
                             ("R_hydro", "热备用"), ("R_bat_hot", "热备用"),
                             ("R_ps_hot", "热备用"), ("R_h2_hot", "热备用"),
                             ("R_caes_hot", "热备用"), ("R_cold_coal", "停备可用"),
                             ("R_cold_gas", "停备可用")):
                col[dst][t] += sum(v for key, v in g(var).items() if key[1] == t)

        # 备用需求列：同 system.py 周峰值自算口径（reserve.py 周一对齐自然周，比例 × 周峰）
        reserve_zones = [z for z in self.data.get("zones", []) if "reserve_requirement" in z]
        for area_zones in group_reserve_zones(reserve_zones).values():
            for t, hot_required, cold_required in reserve_demands(self.data["system"], area_zones):
                col["旋转备用"][t] += hot_required
                col["停备需求"][t] += cold_required

        # 4.5 弃电三列：弃风/弃光含友好站站内弃电；弃水按调节周期电量均摊到逐时功率
        #（E_hydro_curt/（周期小时数×dt），MATLAB plot L609-616 同式，仅库容式机组有该变量组）
        for t in range(T):
            col["弃风"][t] = (sum(v for key, v in g("P_wind_curt").items() if key[1] == t)
                              + sum(v for key, v in g("P_fr_wind_curt").items() if key[1] == t))
            col["弃光"][t] = (sum(v for key, v in g("P_pv_curt").items() if key[1] == t)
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
            # 热备用换算余额始口径：max(供给合计−需求, 0)（MATLAB ReserveHotMargin，2026-11-12 改）
            hot_supply = col["热备用"][t]
            col["热备用"][t] = max(hot_supply - col["旋转备用"][t], 0.0)
            row = dict.fromkeys(BALANCE_HEADERS)
            d = t0 + datetime.timedelta(hours=t * self.dt)
            row["日期"] = f"{d.month}/{d.day} {d.hour}"
            for name, vals in col.items():
                row[name] = vals[t]
            row["发电曲线"] = gen
            row["旋备缺口"] = hot_supply - col["旋转备用"][t]
            row["停备缺口"] = col["停备可用"][t] - col["停备需求"][t]
            row["电力盈亏"] = col["电力不足"][t] + row["旋备缺口"] + row["停备缺口"]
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
