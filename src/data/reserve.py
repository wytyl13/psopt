#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/10
@Author  : niyilong, zhaotianhe（省级备用周切分与分组）；weiyutao（周峰值改自算）
@File    : reserve.py

省级备用的时段切分与分区映射（对方 2026-11 合入，D1-B 改造）。

- reserve_week_ranges：仿真小时按自然周（周一起算）切分，首尾周可不满 168h
- group_reserve_zones：同省分区归组（MATLAB A_province）
- annotate_reserve_week_peaks：loader 出口挂省级周峰值台账（完整自然周口径，
  MATLAB trunc L814-825 P_week_peak 同构；2026-11-12 对齐落地）
- reserve_demands：逐周备用需求 = 比例 × 周峰值；优先读台账（完整自然周），
  无台账回退仿真窗内自然周自算（2026-11-10 待办⑬选 A 定案不读
  weekly_max_load_wan_kw 输入键，对方原版读输入已改）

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


def annotate_reserve_week_peaks(system: dict, zones: list[dict]) -> None:
    """省级周峰值台账：全年曲线按完整自然周取峰、逐时广播，挂 system.static。

    对齐 MATLAB trunc L814-825：P_week_peak 从全年负荷表 P_load_all 按日历完整周取
    max（仿真窗外的负荷小时也计入所在周峰值）。台账值为长度=全年的逐时数组，各入口
    截断均为从头切片 obj[:n]，截后前 n 项恰为窗内小时的周峰值；若未来支持任意起点
    窗口，此语义失效（2026-11-12 对齐落地）。

    Args:
        system (dict): system 段（periods 此时应为全年长度、year / static）。
        zones (list[dict]): 全部分区（未截断）。
    """
    peaks = {}
    for province, area_zones in group_reserve_zones(zones).items():
        load = [0.0] * system["periods"]
        for zone in area_zones:
            zone_load = zone["load"]["timeseries"]["p_load_wan_kw_t"]
            load = [a + b for a, b in zip(load, zone_load)]
        broadcast = [0.0] * system["periods"]
        for hours in reserve_week_ranges(system):
            peak = max(load[h] for h in hours)
            for h in hours:
                broadcast[h] = peak
        peaks[province] = broadcast
    system["static"]["reserve_week_peaks_wan_kw"] = peaks


def reserve_demands(system: dict, area_zones: list[dict]):
    """逐时给出省级热/冷备用需求（比例 × 周峰值）。

    周峰值口径：优先读 loader 挂的台账 reserve_week_peaks_wan_kw（完整自然周，
    MATLAB L814-825）；无台账（测试夹具自建数据）回退为仿真窗内自然周自算
    （短窗首尾不完整周只含窗内小时，与 MATLAB 有小差，见 2026-11-12 对齐记录）。

    Args:
        system (dict): system 段（periods / timestep_h）。
        area_zones (list[dict]): 同省分区列表；各分区负荷曲线逐时求和后逐周取 max。

    Yields:
        tuple: (t, 热备用需求, 冷备用需求)，单位万千瓦。
    """
    ratios = area_zones[0]["reserve_requirement"]["static"]
    hot_ratio = ratios["hot_ratio"]
    cold_ratio = ratios["cold_ratio"]
    T = system["periods"]
    province = area_zones[0].get("province_id") if area_zones else None
    broadcast = system["static"].get("reserve_week_peaks_wan_kw", {}).get(province)
    if broadcast is not None and len(broadcast) >= T:
        for t in range(T):
            yield t, hot_ratio * broadcast[t], cold_ratio * broadcast[t]
        return
    load = [0.0] * T
    for zone in area_zones:
        zone_load = zone["load"]["timeseries"]["p_load_wan_kw_t"]
        load = [a + b for a, b in zip(load, zone_load)]
    for hours in reserve_week_ranges(system):
        peak = max(load[h] for h in hours)
        for t in hours:
            yield t, hot_ratio * peak, cold_ratio * peak
