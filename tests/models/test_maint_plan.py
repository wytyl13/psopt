#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/11/10 16:08
@Author  : weiyutao
@File    : test_maint_plan.py

测试检修前置模型：真输入求解与对算冻结值比对、输入校验报错路径。
对算基准为 doc/ref/火电年度检修 原脚本（容量万千瓦同口径，2026-11-10 逐台一致）。
"""


import json
from pathlib import Path

import pytest

from src.models.maint_plan import solve_maintenance_plan

INPUT = Path(__file__).resolve().parents[2] / "examples" / "maint_plan_input.json"

# 目标年度 12 台检修天数冻结值（万千瓦口径插值）
DAYS = [19, 19, 11, 11, 9, 32, 19, 19, 19, 19, 52, 52]


def _load() -> dict:
    """读检修规划真输入（文件 4KB，直接解析不走夹具）。"""
    return json.loads(INPUT.read_text(encoding="utf-8"))


def test_solve_real_input(empty_model):
    """真输入求解：目标年度天数、均值与总偏差同对算冻结值；8 年 A-C-C-C 循环成立。"""
    result = solve_maintenance_plan(empty_model, _load())

    # 1. 目标年度与工期冻结值
    assert result["target_year"] == 2026
    assert [u["days"] for u in result["units"]] == DAYS
    assert abs(result["mean_wan_kw_day"] - 8296.5) < 1e-9
    assert abs(result["total_dev_wan_kw_day"] - 348.0) < 1e-9
    # 2. A-C-C-C 固定周期：每台任意连续 4 年恰一次 A 级
    for p in result["plan"]:
        levels = p["levels"]
        assert all(levels[y:y + 4].count("A") == 1 for y in range(5))


def test_validate_missing_key(empty_model):
    """缺键报错指明位置（求解前触发）。"""
    data = _load()
    del data["global"]["mip_gap"]
    with pytest.raises(ValueError, match="global 缺键: mip_gap"):
        solve_maintenance_plan(empty_model, data)


def test_validate_bad_values(empty_model):
    """越界与档重叠报错：n_years、工期表重叠、机组缺键（报文含机组名）。"""
    data = _load()
    data["global"]["n_years"] = 7
    with pytest.raises(ValueError, match="n_years"):
        solve_maintenance_plan(empty_model, data)

    data = _load()
    data["duration_table"][1]["cap_lo_wan_kw"] = 15  # 与首档 [10, 20) 重叠
    with pytest.raises(ValueError, match="重叠"):
        solve_maintenance_plan(empty_model, data)

    data = _load()
    del data["units"][0]["capacity_wan_kw"]
    with pytest.raises(ValueError, match="海口电厂新厂_#1"):
        solve_maintenance_plan(empty_model, data)
