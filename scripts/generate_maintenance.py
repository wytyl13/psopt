#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/03 16:41
@Author  : weiyutao
@File    : generate_maintenance.py

按低谷检修规则为煤电机组生成 maintenance_t 时序，就地写回数据文件（保留注释，改前自动备份 .bak）。
规则登记在 DECISIONS.md「煤电检修低谷生成规则」，待后端提供真实检修计划后替换。
"""

import re
import sys
import json
import shutil
from pathlib import Path
from datetime import date, timedelta
from typing import List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.data.loader import DataLoader

# 规则参数（出处：DECISIONS.md）
SEASON_DAYS = 120    # 检修季长度：日均负荷最低的连续 120 天
MAX_PARALLEL = 3     # 同日最多并行检修台数

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "examples" / "psopt_data_1030_已填充_标注版(1).json"


def plan_maintenance(load_curve: List[float], coal_units: List[dict], year: int) -> List[Tuple[str, int, int, float]]:
    """排检修计划：返回 [(uid, 起始日序号, 天数, p_nom)]，按装机从大到小。

    1. 逐日均值 -> 2. 找最低连续 SEASON_DAYS 天为检修季 -> 3. 大机组优先，
    4. 每台取检修季内最早满足并行数 < MAX_PARALLEL 的起始日。
    """
    # 1. 小时曲线折成逐日均值
    if len(load_curve) % 24 != 0:
        raise ValueError(f"负荷曲线长度 {len(load_curve)} 不是 24 的整数倍，无法按日折算")
    days = len(load_curve) // 24
    daily_avg = [sum(load_curve[d * 24:(d + 1) * 24]) / 24 for d in range(days)]

    # 2. 检修季 = 日均负荷之和最低的连续 SEASON_DAYS 天（并列取最早）
    season_sums = [sum(daily_avg[s:s + SEASON_DAYS]) for s in range(days - SEASON_DAYS + 1)]
    season = season_sums.index(min(season_sums))
    season_start_date = date(year, 1, 1) + timedelta(days=season)
    print(f"检修季：第 {season + 1}~{season + SEASON_DAYS} 天（{season_start_date} 起 120 天）")

    # 3. 机组按装机从大到小依次安排
    occupancy = [0] * days
    plans: List[Tuple[str, int, int, float]] = []
    for unit in sorted(coal_units, key=lambda u: u["p_nom_wan_kw"], reverse=True):
        n = unit["static"]["maintenance_day"]
        # 4. 起始日取检修季内最早满足全程并行数 < MAX_PARALLEL 的位置
        for start in range(season, season + SEASON_DAYS - n + 1):
            if all(occupancy[d] < MAX_PARALLEL for d in range(start, start + n)):
                break
        else:
            raise ValueError(f"机组 {unit['uid']} 无法安排：检修季 {SEASON_DAYS} 天、并行上限 {MAX_PARALLEL} 下容量不足")
        for d in range(start, start + n):
            occupancy[d] += 1
        plans.append((unit["uid"], start, n, unit["p_nom_wan_kw"]))
        s = date(year, 1, 1) + timedelta(days=start)
        e = date(year, 1, 1) + timedelta(days=start + n - 1)
        print(f"  {unit['uid']}（{unit['p_nom_wan_kw']}万kW，{n}天）：{s} ~ {e}")
    return plans


def curve_text(start: int, n: int, periods: int) -> str:
    """生成 maintenance_t 数组文本：检修日为 1，按小时展开到 periods 长。"""
    days = periods // 24
    day_flag = [1 if start <= d < start + n else 0 for d in range(days)]
    hourly = [day_flag[d] for d in range(days) for _ in range(24)]
    return ", ".join(str(v) for v in hourly)


def insert_timeseries(raw: str, uid: str, arr: str) -> Tuple[str, bool]:
    """在机组 static 块闭合后插入 timeseries.maintenance_t；已存在则原样返回。

    1. 定位 uid -> 2. 定位 maintenance_day 后 static 的闭合 } -> 3. 在其后插入。
    """
    # 1. 机组块内若已有 timeseries 则跳过（重跑保护）
    i = raw.find(f'"{uid}"')
    if i == -1:
        raise ValueError(f"文件中找不到机组 {uid}")
    # 2. maintenance_day 是 static 最后一个键，其后的 } 即 static 闭合
    m = re.search(r'"maintenance_day":\s*\d+', raw[i:])
    close = i + m.end() + raw[i + m.end():].find("}")
    if '"timeseries"' in raw[i:close + 1]:
        return raw, False
    # 3. 插入为 static 的兄弟键，缩进与 p_nom_wan_kw 一致（12/14 空格）
    insert = (',\r\n            "timeseries": {\r\n'
              '              "maintenance_t": [' + arr + ']\r\n'
              '            }')
    return raw[:close + 1] + insert + raw[close + 1:], True


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH

    # 1. 读数据（DataLoader 剥注释解析）
    data = DataLoader(str(path)).load()
    zone = data["zones"][0]
    load_curve = zone["load"]["timeseries"]["p_load_wan_kw_t"]
    coal_units = zone["coal"]["units"]

    # 2. 排计划
    plans = plan_maintenance(load_curve, coal_units, data["system"]["year"])

    # 3. 文本手术：逐机组插入，先在内存串上全部完成再写文件
    with open(path, encoding="utf-8", newline="") as f:
        raw = f.read()
    written = 0
    for uid, start, n, _ in plans:
        raw, changed = insert_timeseries(raw, uid, curve_text(start, n, data["system"]["periods"]))
        written += changed
    if written != len(coal_units):
        raise ValueError(f"应写入 {len(coal_units)} 台，实际写入 {written} 台（部分机组已有 timeseries？），未写文件")

    # 4. 备份后写回（.bak 已存在则保留原始那份）
    bak = path.with_name(path.name + ".bak")
    if not bak.exists():
        shutil.copy2(path, bak)
        print(f"备份：{bak.name}")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(raw)
    print(f"已写回 {written} 台机组的 maintenance_t：{path.name}")


if __name__ == "__main__":
    main()
