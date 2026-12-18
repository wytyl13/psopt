# tests/conftest.py
"""
Pytest 全局夹具。
数据夹具统一读真实算例 JSON 截 N=24（与 scripts/check_one.py 同口径），
不再维护手搓 Mock 数据（旧夹具键落后于模块改造，是历史失败主因）。
"""

from pathlib import Path

import pytest
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter
from src.data.loader import DataLoader

N = 24  # 测试截断时段数（照 check_one 口径）


@pytest.fixture
def empty_model():
    """返回一个干净的 Gurobi 模型容器。"""
    return Model(solver=GurobiAdapter())


def _truncate(obj, T):
    """长度等于全年的时序截到 N，其余结构递归（与 scripts/check_one.py 同口径）。"""
    if isinstance(obj, dict):
        return {k: _truncate(v, T) for k, v in obj.items()}
    if isinstance(obj, list):
        return obj[:N] if len(obj) == T else [_truncate(v, T) for v in obj]
    return obj


@pytest.fixture(scope="session")
def mini_system_data():
    """真实算例数据截 N=24（1 分区、12 煤电 + 19 气电 + 全部乙模块）。

    供暖日历 is_heating_t 保留全年长度（煤电检修开工可行集按全年计算）。
    session 级缓存：json 解析 8760 长时序只做一次；测试不得改写返回结构。
    """
    path = Path(__file__).resolve().parents[1] / "examples" / "psopt_data_1030_已填充_标注版(1).json"
    raw = DataLoader(str(path), is_local_dev=True).load()
    T = raw["system"]["periods"]
    heating_annual = raw["system"]["timeseries"]["is_heating_t"]
    raw = _truncate(raw, T)
    raw["system"]["timeseries"]["is_heating_t"] = heating_annual
    raw["system"]["periods"] = N
    for zone in raw["zones"]:  # 旧算例没有最小响应时长键（load.py 2026-12-17 起必读），按新算例的值补 1
        for comp in zone.get("demand_response", {}).get("companies", []):
            comp["static"].setdefault("min_response_duration_h", 1.0)
    return raw
