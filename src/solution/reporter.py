# src/psopt/solution/reporter.py
"""
报表生成模块。
负责把求解结果汇总为成本、碳排放、新能源利用率等核心指标，并导出为 Excel。
"""

import os
from typing import Dict, Any
import pandas as pd
import logging

logger = logging.getLogger(__name__)


class Reporter:
    """结果汇总与报表生成器。"""

    def __init__(self, solution: Dict[str, Any], data: Dict[str, Any]):
        self.sol = solution
        self.data = data
        self.T = data["system"]["periods"]
        self.dt = data["system"]["timestep_h"]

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

        # 碳排放
        for zone in self.data.get("zones", []):
            for res_type, var_name in [("coal", "P_coal"), ("gas", "P_gas")]:
                for unit in zone.get(res_type, {}).get("units", []):
                    uid = unit["uid"]
                    factor = unit["static"].get("co2_factor_t_per_wan_kwh", 0.0)
                    for t in range(self.T):
                        val = self.sol.get(var_name, {}).get((uid, t), 0.0)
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
