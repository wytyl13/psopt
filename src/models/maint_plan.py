#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/10 15:30
@Author  : weiyutao
@File    : maint_plan.py

火电年度检修等级规划模型（检修前置模型），对应《火电检修.pdf》（doc/ref/火电年度检修/）。
8 年规划期、A-C-C-C 四年固定循环；目标为年度容量加权检修工作量对 8 年均值的
总绝对偏差最小。两阶段求解：阶段 1 最小化总偏差，阶段 2 锁定目标后以固定权重
Σ(i+1)·y·x 作为次级目标打破平局，保证解唯一、跨求解器可复现。
输入键见 examples/maint_plan_input.json，输出键见 API.md 检修规划接口。
"""


import math
from typing import List, NamedTuple, Optional, Tuple

from ..core.model import Model

THREADS = 1      # 固定单线程保证可复现（与原脚本一致）
LOCK_EPS = 1e-4  # 阶段 2 目标锁定约束的放松量（吸收求解器 gap 浮点差）


class _Prepared(NamedTuple):
    """入口校验通过后的派生参数（下标 i 对应参与检修机组列表）。"""

    start_year: int
    target: int
    n_years: int
    time_limit_s: float
    mip_gap: float
    names: List[str]
    cap: List[float]
    days_a: List[int]
    days_c: List[int]
    fixed: List[Optional[int]]
    qbar: float


def _interp_days(cap: float, table: List[dict]) -> Tuple[int, int]:
    """容量（万千瓦）→（A 级工期, C 级工期）天数。

    Args:
        cap (float): 机组容量（万千瓦）。
        table (List[dict]): 检修工期表（已按 cap_lo_wan_kw 升序），区间左闭右开，
            区间外取边界值，区间空档取下一档下限。

    Returns:
        Tuple[int, int]: (A 级工期, C 级工期)，单位天，插值向上取整。
    """

    def _pick(lo_key: str, hi_key: str) -> int:
        # 1. 低于首档下限取首档下限；达到末档上限取末档上限
        if cap < table[0]["cap_lo_wan_kw"]:
            return int(table[0][lo_key])
        if cap >= table[-1]["cap_hi_wan_kw"]:
            return int(table[-1][hi_key])
        # 2. 命中档：线性插值，round 9 位防浮点误差多进一天
        for row in table:
            lo, hi = row["cap_lo_wan_kw"], row["cap_hi_wan_kw"]
            if lo <= cap < hi:
                t = row[lo_key] + (row[hi_key] - row[lo_key]) / (hi - lo) * (cap - lo)
                return int(math.ceil(round(t, 9)))
        # 3. 档间空档：取下一档下限
        return int(next(r[lo_key] for r in table if r["cap_lo_wan_kw"] > cap))

    return _pick("level_a_days_lo", "level_a_days_hi"), _pick("level_c_days_lo", "level_c_days_hi")


def _prepare(data: dict) -> _Prepared:
    """入口校验一次并派生模型参数；缺键、越界立即报错并指明位置。

    Args:
        data (dict): 检修规划输入（examples/maint_plan_input.json 结构）。

    Returns:
        _Prepared: 派生参数（参与检修机组、A/C 工期、8 年均值工作量等）。
    """
    # 1. global 段：五键齐全，n_years 固定 8，目标年度在 1..n_years
    g = data.get("global")
    if not isinstance(g, dict):
        raise ValueError("maint_plan 输入缺 global 段")
    for key in ("start_year", "target_year_index", "n_years", "time_limit_s", "mip_gap"):
        if key not in g:
            raise ValueError(f"global 缺键: {key}")
    if g["n_years"] != 8:
        raise ValueError(f"global.n_years 须为 8（固定两个 A-C-C-C 循环），实际 {g['n_years']}")
    if not 1 <= g["target_year_index"] <= g["n_years"]:
        raise ValueError(f"global.target_year_index 须在 1~{g['n_years']}，实际 {g['target_year_index']}")
    if g["time_limit_s"] <= 0:
        raise ValueError(f"global.time_limit_s 须为正，实际 {g['time_limit_s']}")
    if not 0 <= g["mip_gap"] < 1:
        raise ValueError(f"global.mip_gap 须在 [0, 1)，实际 {g['mip_gap']}")

    # 2. units 段：非空，四键齐全，容量为正，fixed_cycle 为空或 1~4
    units = data.get("units")
    if not isinstance(units, list) or not units:
        raise ValueError("maint_plan 输入缺 units 段或为空")
    for pos, u in enumerate(units):
        for key in ("name", "capacity_wan_kw", "participate", "fixed_cycle"):
            if key not in u:
                raise ValueError(f"units[{pos}]（{u.get('name', '?')}）缺键: {key}")
        if u["capacity_wan_kw"] <= 0:
            raise ValueError(f"units[{pos}]（{u['name']}）capacity_wan_kw 须为正，实际 {u['capacity_wan_kw']}")
        if u["fixed_cycle"] is not None and u["fixed_cycle"] not in (1, 2, 3, 4):
            raise ValueError(f"units[{pos}]（{u['name']}）fixed_cycle 须为 1~4 或 null，实际 {u['fixed_cycle']}")
    units_in = [u for u in units if u["participate"]]
    if not units_in:
        raise ValueError("units 中没有参与检修（participate=true）的机组")

    # 3. duration_table 段：非空，六键齐全，各档 lo<hi，升序不重叠
    table = data.get("duration_table")
    if not isinstance(table, list) or not table:
        raise ValueError("maint_plan 输入缺 duration_table 段或为空")
    dur_keys = ("cap_lo_wan_kw", "cap_hi_wan_kw", "level_a_days_lo", "level_a_days_hi",
                "level_c_days_lo", "level_c_days_hi")
    for pos, row in enumerate(table):
        for key in dur_keys:
            if key not in row:
                raise ValueError(f"duration_table[{pos}] 缺键: {key}")
        if row["cap_lo_wan_kw"] >= row["cap_hi_wan_kw"]:
            raise ValueError(f"duration_table[{pos}] 容量下限须小于上限")
    table.sort(key=lambda r: r["cap_lo_wan_kw"])
    for prev, cur in zip(table, table[1:]):
        if cur["cap_lo_wan_kw"] < prev["cap_hi_wan_kw"]:
            raise ValueError(f"duration_table 容量档重叠: [{prev['cap_lo_wan_kw']}, {prev['cap_hi_wan_kw']}) "
                             f"与 [{cur['cap_lo_wan_kw']}, {cur['cap_hi_wan_kw']})")

    # 4. 派生：参与机组的容量、A/C 工期、指定方案与 8 年均值工作量 Qbar
    cap = [u["capacity_wan_kw"] for u in units_in]
    days = [_interp_days(c, table) for c in cap]
    n_years = g["n_years"]
    qbar = sum(c * (2 * a + (n_years - 2) * c_days) for c, (a, c_days) in zip(cap, days)) / n_years
    return _Prepared(
        start_year=g["start_year"], target=g["target_year_index"], n_years=n_years,
        time_limit_s=g["time_limit_s"], mip_gap=g["mip_gap"],
        names=[u["name"] for u in units_in], cap=cap,
        days_a=[a for a, _ in days], days_c=[c for _, c in days],
        fixed=[u["fixed_cycle"] for u in units_in], qbar=qbar,
    )


def solve_maintenance_plan(model: Model, data: dict) -> dict:
    """构建并两阶段求解检修等级规划模型，返回规划结果。

    Args:
        model (Model): 已挂接求解器适配器的模型容器（mip_gap 在适配器构造时传入）。
        data (dict): 检修规划输入（examples/maint_plan_input.json 结构）。

    Returns:
        dict: 目标年度检修安排 units、8 年等级与工期 plan、年度工作量 workload 等。
    """
    # 1. 入口校验与派生参数
    p = _prepare(data)
    n = len(p.names)
    years = range(1, p.n_years + 1)

    # ==================== 2. 模型变量 ====================
        # 【二元变量：检修等级】x[i,y]=1 第 y 年 A 级检修，0 为 C 级。
    x = model.add_var("x_maint", [(i, y) for i in range(n) for y in years], lb=0, ub=1, vtype="B")
        # 【连续变量：年度工作量偏差上界】dev[y] >= |Q_y - Qbar|。
    dev = model.add_var("dev_maint", list(years), lb=0.0, vtype="C")

    # ==================== 3. 约束 ====================
        # 【约束1：绝对值线性化】Q_y - Qbar <= dev_y 且 Qbar - Q_y <= dev_y，
        # 其中 Q_y = Σ_i P_i·[DA_i·x + DC_i·(1-x)]。
    q = {y: sum(p.cap[i] * p.days_c[i] + p.cap[i] * (p.days_a[i] - p.days_c[i]) * x[(i, y)]
                for i in range(n)) for y in years}
    for y in years:
        model.add_constr(q[y] - p.qbar <= dev[(y,)], name=f"dev_up_{y}")
        model.add_constr(p.qbar - q[y] <= dev[(y,)], name=f"dev_lo_{y}")
        # 【约束2：A-C-C-C 固定周期】任意连续四年恰有一次 A 级检修（y=1..5），
        # 隐含 x[i,y+4]=x[i,y]，8 年内每台恰两次 A 级。
    for i in range(n):
        for y0 in range(1, p.n_years - 2):
            model.add_constr(sum(x[(i, t)] for t in range(y0, y0 + 4)) == 1, name=f"cycle_{i}_{y0}")
        # 【约束3：指定循环方案】方案 k 表示第 k 年 A 级。
        if p.fixed[i] is not None:
            model.add_constr(x[(i, p.fixed[i])] == 1, name=f"fix_{i}")

    # ==================== 4. 两阶段求解 ====================
    # 1. 阶段 1：最小化总绝对偏差；TimeLimit/Threads 原生参数名 Gurobi/COPT 通用
    model.set_param("TimeLimit", p.time_limit_s)
    model.set_param("Threads", THREADS)
    model.set_objective(sum(dev[(y,)] for y in years), "minimize")
    status = model.solve()
    obj1 = model.get_objval()
    if obj1 is None:
        raise RuntimeError(f"检修规划阶段 1 未得到可行解，求解状态: {status}")
    # 2. 阶段 2：锁定阶段 1 目标不劣于最优值，改以固定权重 Σ(i+1)·y·x 打破平局
    model.add_constr(sum(dev[(y,)] for y in years) <= obj1 * (1 + p.mip_gap) + LOCK_EPS, name="lock_obj")
    model.set_objective(sum((i + 1) * y * x[(i, y)] for i in range(n) for y in years), "minimize")
    status = model.solve()
    if model.get_objval() is None:
        raise RuntimeError(f"检修规划阶段 2 未得到可行解，求解状态: {status}")

    # ==================== 5. 结果组装 ====================
    # 1. 取每台每年等级（A/C）与对应工期
    level = {(i, y): "A" if model.get_value(x[(i, y)]) > 0.5 else "C" for i in range(n) for y in years}
    days_of = {(i, y): p.days_a[i] if level[(i, y)] == "A" else p.days_c[i] for i in range(n) for y in years}
    # 2. 回算年度工作量与总绝对偏差（不读 dev 变量值）
    qy = {y: sum(p.cap[i] * days_of[(i, y)] for i in range(n)) for y in years}
    total_dev = sum(abs(qy[y] - p.qbar) for y in years)
    # 3. 输出：目标年度安排 + 8 年计划 + 年度工作量（plan/workload 下标 y-1 对应第 y 年）
    return {
        "target_year": p.start_year + p.target - 1,
        "units": [
            {"name": p.names[i], "capacity_wan_kw": p.cap[i],
             "level": level[(i, p.target)], "days": days_of[(i, p.target)]}
            for i in range(n)
        ],
        "plan": [
            {"name": p.names[i],
             "levels": [level[(i, y)] for y in years],
             "days": [days_of[(i, y)] for y in years]}
            for i in range(n)
        ],
        "workload": [
            {"year": p.start_year + y - 1, "q_wan_kw_day": qy[y],
             "dev_wan_kw_day": abs(qy[y] - p.qbar), "n_level_a": sum(level[(i, y)] == "A" for i in range(n))}
            for y in years
        ],
        "mean_wan_kw_day": p.qbar,
        "total_dev_wan_kw_day": total_dev,
    }
