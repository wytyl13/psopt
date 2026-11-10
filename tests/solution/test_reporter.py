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
