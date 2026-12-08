# tests/solution/test_reporter.py
"""测试报表生成器。"""
import pytest
from src.solution.reporter import Reporter
from tests.conftest import N

def test_compute_summary(mini_system_data):
    """用真实机组 uid 构造解，数值核对碳排放汇总（煤电煤耗曲线×吨煤因子 + 气电电量因子）。"""
    zone = mini_system_data["zones"][0]
    gas = zone["gas"]["units"][0]
    coal = zone["coal"]["units"][0]
    p_gas, p_coal, u_coal = 5.0, 10.0, 1.0
    dt = mini_system_data["system"]["timestep_h"]
    sol_data = {
        "P_gas": {(gas["uid"], t): p_gas for t in range(N)},
        "P_coal": {(coal["uid"], t): p_coal for t in range(N)},
        "u_coal": {(coal["uid"], t): u_coal for t in range(N)},
    }

    reporter = Reporter(sol_data, mini_system_data)
    summary = reporter.compute_summary()

    st = coal["static"]
    expected = ((st["fuel_a"] * p_coal ** 2 + st["fuel_b"] * p_coal + st["fuel_c"] * u_coal) * 1e4
                * st["co2_factor_t_per_t_coal"] + p_gas * gas["static"]["co2_factor_t_per_wan_kwh"]) * dt * N
    assert summary["total_co2_t"] == pytest.approx(expected)


def test_build_overhaul():
    """煤电检修计划：只返回完整工期段（段长 = ceil(24×maintenance_day)），每段一行 8 列；窗末截断段与无段机组不出行。"""
    T = 400
    data = {"system": {"periods": T, "timestep_h": 1},
            "zones": [{"coal": {"units": [
                {"uid": "A", "p_nom_wan_kw": 33.0, "static": {"maintenance_day": 1.0}},  # L=24
                {"uid": "B", "p_nom_wan_kw": 35.0, "static": {"maintenance_day": 9}},     # L=216
                {"uid": "C", "p_nom_wan_kw": 9.0, "static": {"maintenance_day": 9}}]}}]}
    # A 两段完整；B [200,400) 共 200h < 216 被窗末截断；C 无段
    on = list(range(24, 48)) + list(range(200, 224))
    sol_data = {"m_coal": {("A", t): 1.0 for t in on} | {("B", t): 1.0 for t in range(200, T)}}

    rows = Reporter(sol_data, data).build_overhaul()

    assert [(r["uid"], r["start_hour"], r["end_hour"]) for r in rows] == [("A", 24, 47), ("A", 200, 223)]
    assert [(r["start_week"], r["end_week"]) for r in rows] == [(0, 0), (1, 1)]  # 周号 = 小时 // 168
    row = rows[1]
    assert list(row) == ["uid", "p_nom_wan_kw", "start_week", "end_week",
                         "start_hour", "end_hour", "days", "source"]
    assert (row["p_nom_wan_kw"], row["days"], row["source"]) == (33.0, 1.0, "optimized")
