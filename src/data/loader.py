# src/psopt/data/loader.py
"""
本模块负责将磁盘上的 JSON/JSONC 文件加载为 Python 字典。
支持剥离 JSONC 注释，主要用于本地调试。
"""

import json
import re
from typing import Dict, Any
import calendar

from .reserve import annotate_reserve_week_peaks


def expand_monthly_hydro(data: Dict[str, Any]) -> None:
    """水电机组月度出力曲线展开为逐小时：每月各小时取该月的值。"""
    year = data["system"]["year"]
    month_hours = [calendar.monthrange(year, m)[1] * 24 for m in range(1, 13)]
    T = data["system"]["periods"]
    if sum(month_hours) != T:
        raise ValueError(f"年份 {year} 展开的全年小时数 {sum(month_hours)} 与 periods {T} 不一致")

    for zone in data["zones"]:
        for unit in zone.get("hydro", {}).get("units", []):
            for key in ("avg_output_wan_kw_t", "expected_output_wan_kw_t", "forced_output_wan_kw_t"):
                curve = unit.get("timeseries", {}).get(key)
                if curve is None or len(curve) == T:
                    continue
                if len(curve) == 12:
                    unit["timeseries"][key] = [v for v, h in zip(curve, month_hours) for _ in range(h)]
                else:
                    raise ValueError(f"[{zone['zone_id']}] 水电 {unit['uid']} {key} 长度须为 12（月度）或 {T}（小时），实际 {len(curve)}")

class DataLoader:
    """数据加载器。"""

    def __init__(self, file_path: str, is_local_dev: bool = True):
        """
        Args:
            file_path: 文件路径
            is_local_dev: 是否为本地开发模式。若为 True，则允许剥离注释；若为 False，严格要求标准 JSON。
        """
        self.file_path = file_path
        self.is_local_dev = is_local_dev

    def _strip_comments(self, text: str) -> str:
        """剥离 JSONC 注释，仅在本地开发时启用。"""
        text = re.sub(r'/\*.*?\*/', '', text, flags=re.DOTALL)
        text = re.sub(r'//.*', '', text)
        return text

    def load(self) -> Dict[str, Any]:
        """读取并解析文件。"""
        with open(self.file_path, 'r', encoding='utf-8') as f:
            content = f.read()

        if self.is_local_dev:
            content = self._strip_comments(content)

        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            raise ValueError(f"数据解析失败: {e}")

        expand_monthly_hydro(data)
        annotate_reserve_week_peaks(data["system"], data["zones"])
        return data