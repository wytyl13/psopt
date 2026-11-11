#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/10
@Author  : niyilong, zhaotianhe（省级备用周切分与分组）；weiyutao（周峰值改自算）
@File    : reserve.py

省级备用的时段切分与分区映射（对方 2026-11 合入，D1-B 改造）。

- reserve_week_ranges：仿真小时按自然周（周一起算）切分，首尾周可不满 168h
- group_reserve_zones：同省分区归组（MATLAB A_province）
- reserve_demands：逐周备用需求 = 比例 × 周峰值；周峰值从组内各分区负荷曲线
  逐时求和后逐周取 max 自算（MATLAB L814-821 口径；2026-11-10 待办⑬选 A
  定案不读 weekly_max_load_wan_kw 输入键，对方原版读输入已改）

对应文档：
- MATLAB doc/matlab/synergy_hainan_30_quick.m：1.22 按省汇总每周负荷峰值
  L828–841、3.18 周负荷峰值与备用 L1482–1502
"""

from collections import defaultdict
from datetime import datetime


def reserve_week_ranges(system: dict) -> list[range]:
    """将仿真小时分配给周一开始的自然周，首尾周可只覆盖部分小时。

    Args:
        system (dict): system 段（读 static.reserve_start_time，缺省当年 1 月 1 日 0 时）。

    Returns:
        list[range]: 每个自然周覆盖的小时区间列表。
    """
    start = datetime.fromisoformat(
        system["static"].get("reserve_start_time", f"{system['year']}-01-01T00:00:00")
    )
    if start.tzinfo is not None or start.minute or start.second or start.microsecond:
        raise ValueError("reserve_start_time 须为无时区的整点时间")
    # MATLAB weekStart 对每个小时取当周周一。第一个周界距仿真起点可能不足 168 小时。
    hours_to_monday = (7 - start.weekday()) * 24 - start.hour
    T = system["periods"]
    boundaries = [0, *range(hours_to_monday, T, 168), T]
    return [range(a, b) for a, b in zip(boundaries, boundaries[1:])]


def group_reserve_zones(zones: list[dict]) -> dict[str, list[dict]]:
    """将同一省份的分区分到同一组（MATLAB A_province）。

    Args:
        zones (list[dict]): 分区列表（zone 须含 province_id）。

    Returns:
        dict: 省份 ID → 该省分区列表。
    """
    groups = defaultdict(list)
    for zone in zones:
        groups[zone["province_id"]].append(zone)
    return groups


def reserve_demands(system: dict, area_zones: list[dict]):
    """逐时给出省级热/冷备用需求（比例 × 周峰值，周峰值自算）。

    Args:
        system (dict): system 段（periods / timestep_h）。
        area_zones (list[dict]): 同省分区列表；各分区负荷曲线逐时求和后逐周取 max。

    Yields:
        tuple: (t, 热备用需求, 冷备用需求)，单位万千瓦。
    """
    ratios = area_zones[0]["reserve_requirement"]["static"]
    hot_ratio = ratios["hot_ratio"]
    cold_ratio = ratios["cold_ratio"]
    load = [0.0] * system["periods"]
    for zone in area_zones:
        zone_load = zone["load"]["timeseries"]["p_load_wan_kw_t"]
        load = [a + b for a, b in zip(load, zone_load)]
    for hours in reserve_week_ranges(system):
        peak = max(load[h] for h in hours)
        for t in hours:
            yield t, hot_ratio * peak, cold_ratio * peak
