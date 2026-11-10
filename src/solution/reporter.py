# src/psopt/solution/reporter.py
"""
报表生成模块。
负责把求解结果汇总为成本、碳排放、新能源利用率等核心指标，并导出为 Excel；
以及逐小时电力平衡表（格式对齐 doc/电力平衡表.xlsx 模板）。
"""

import datetime
import os
from typing import Any, Dict
import pandas as pd
import logging

logger = logging.getLogger(__name__)

# 电力平衡表列序（对齐 doc/电力平衡表.xlsx 模板；相对模板：删「一体化抽」加「光热」，
# 三个列名带括号备注与模板的差异口径，定案见 DECISIONS 2026-11-07）
BALANCE_HEADERS = [
    "日期", "核电", "煤电最小技术出力", "生物质最小技术出力", "气电最小技术出力",
    "水电强迫", "煤电可调", "生物质可调", "气电可调", "启停调峰气电",
    "一体化（风光储，无抽水）", "水电可调", "风电", "光伏", "光热",
    "电力不足", "抽水蓄能", "新型储能（电池+氢+压空）", "发电曲线", "修正后负荷曲线",
    "需求响应", "送电曲线", "本地负荷", "水火备用（含电池抽蓄）", "旋转备用",
    "旋备缺口", "停备缺口", "电力盈亏",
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
                    col["煤电最小技术出力"][t] += p_min * u
                    col["煤电可调"][t] += g("P_coal").get((uid, t), 0.0) - p_min * u

                for unit in zone.get("biomass", {}).get("units", []):
                    uid, st = unit["uid"], unit["static"]
                    p_min = unit["p_nom_wan_kw"] * (h * st["p_min_ratio_heating"]
                                                    + (1 - h) * st["p_min_ratio_nonheating"])
                    u = g("u_bio").get((uid, t), 0.0)
                    col["生物质最小技术出力"][t] += p_min * u
                    col["生物质可调"][t] += g("P_bio").get((uid, t), 0.0) - p_min * u

                for unit in zone.get("gas", {}).get("units", []):
                    uid, st = unit["uid"], unit["static"]
                    if st.get("mode") == "启停调峰":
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
                    forced = (unit["timeseries"]["forced_output_wan_kw_t"][t]
                              if unit["type"] == "ror" else 0.0)
                    col["水电强迫"][t] += forced
                    col["水电可调"][t] += g("P_hydro").get((uid, t), 0.0) - forced

                for seg, var in (("wind", "P_wind_act"), ("pv", "P_pv_act")):
                    for farm in zone.get(seg, {}).get("farms", []):
                        col["风电" if seg == "wind" else "光伏"][t] += g(var).get((farm["uid"], t), 0.0)

                for unit in zone.get("csp", {}).get("units", []):
                    col["光热"][t] += g("P_csp").get((unit["uid"], t), 0.0)

                for st_ in zone.get("re_integrated", {}).get("stations", []):
                    col["一体化（风光储，无抽水）"][t] += g("P_fr_out").get((st_["uid"], t), 0.0)

                for unit in zone.get("pumped_hydro", {}).get("units", []):
                    uid = unit["uid"]
                    col["抽水蓄能"][t] += (g("P_ps_g").get((uid, t), 0.0)
                                           - g("P_ps_p").get((uid, t), 0.0))

                for uid in [u["uid"] for u in zone.get("battery", {}).get("units", [])]:
                    col["新型储能（电池+氢+压空）"][t] += (g("P_bat_d").get((uid, t), 0.0)
                                                           - g("P_bat_c").get((uid, t), 0.0))
                for uid in [u["uid"] for u in zone.get("hydrogen", {}).get("units", [])]:
                    col["新型储能（电池+氢+压空）"][t] += (g("P_h2_fc").get((uid, t), 0.0)
                                                           - g("P_h2_el").get((uid, t), 0.0))
                for uid in [u["uid"] for u in zone.get("caes", {}).get("units", [])]:
                    col["新型储能（电池+氢+压空）"][t] += (g("P_caes_d").get((uid, t), 0.0)
                                                           - g("P_caes_c").get((uid, t), 0.0))

                zone_id = zone["zone_id"]
                col["电力不足"][t] += g("P_shed").get((zone_id, t), 0.0)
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

        # 4. 备用三列（水火备用含电池/抽蓄热备用；需求按周最大负荷，同 system.py 53 周口径）
        for t in range(T):
            for var, dst in (("R_hot_coal", "水火备用（含电池抽蓄）"), ("R_hot_gas", "水火备用（含电池抽蓄）"),
                             ("R_hydro", "水火备用（含电池抽蓄）"), ("R_bat_hot", "水火备用（含电池抽蓄）"),
                             ("R_ps_hot", "水火备用（含电池抽蓄）"), ("R_cold_coal", "停备可用"),
                             ("R_cold_gas", "停备可用")):
                col[dst][t] += sum(v for key, v in g(var).items() if key[1] == t)

        for zone in self.data.get("zones", []):
            res_req = zone.get("reserve_requirement", {})
            hot_ratio = res_req.get("static", {}).get("hot_ratio", 0.0)
            cold_ratio = res_req.get("static", {}).get("cold_ratio", 0.0)
            # 周峰值同 system.py 自算（MATLAB L814-821：负荷曲线逐周取 max，weekly_max_load_wan_kw 输入键已废除）
            load_t = zone["load"]["timeseries"]["p_load_wan_kw_t"]
            for w_idx in range(53):
                start_t = w_idx * 168
                end_t = min(start_t + 168, T)
                if start_t >= T:
                    break
                # if w_idx >= len(weekly_max_load):
                #     break
                max_load_w = max(load_t[start_t:end_t])
                for t in range(start_t, end_t):
                    col["旋转备用"][t] += hot_ratio * max_load_w
                    col["停备需求"][t] += cold_ratio * max_load_w

        # 5. 派生四列 + 日期，按列序组装
        rows = []
        t0 = datetime.datetime(year, 1, 1)
        for t in range(T):
            gen = (col["核电"][t] + col["煤电最小技术出力"][t] + col["煤电可调"][t]
                   + col["生物质最小技术出力"][t] + col["生物质可调"][t]
                   + col["气电最小技术出力"][t] + col["气电可调"][t] + col["启停调峰气电"][t]
                   + col["一体化（风光储，无抽水）"][t] + col["水电强迫"][t] + col["水电可调"][t]
                   + col["风电"][t] + col["光伏"][t] + col["光热"][t])
            row = dict.fromkeys(BALANCE_HEADERS)
            d = t0 + datetime.timedelta(hours=t * self.dt)
            row["日期"] = f"{d.month}/{d.day} {d.hour}"
            for name, vals in col.items():
                row[name] = vals[t]
            row["发电曲线"] = gen
            row["旋备缺口"] = col["水火备用（含电池抽蓄）"][t] - col["旋转备用"][t]
            row["停备缺口"] = col["停备可用"][t] - col["停备需求"][t]
            row["电力盈亏"] = col["电力不足"][t] + row["旋备缺口"] + row["停备缺口"]
            rows.append(row)

        return {"headers": list(BALANCE_HEADERS),
                "rows": [[r[h] for h in BALANCE_HEADERS] for r in rows]}
    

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
