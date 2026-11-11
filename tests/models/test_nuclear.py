"""测试核电基础连续出力模型。"""

import pytest

from src.models.nuclear import build_nuclear
from tests.models.peer_mock import make_mini_system_data


@pytest.fixture
def mini_system_data():
    """极简 Mock（协作者口径，盖住 conftest 的真实数据夹具）。"""
    return make_mini_system_data()


@pytest.fixture
def nuclear_unit(mini_system_data):
    unit = {
        "uid": "N1",
        "p_nom_wan_kw": 10.0,
        "static": {
            "p_min_ratio": 0.1,
            "ramp_up_wan_kw_per_h": 2.0,
            "ramp_down_wan_kw_per_h": 2.0,
            "fuel_cost_wan_yuan_per_wan_kwh": 0.18,
            "fom_wan_yuan_per_wan_kw_year": 45.0,
        },
        "timeseries": {"maintenance_t": [0, 1, 0]},
    }
    mini_system_data["zones"][0]["nuclear"]["units"] = [unit]
    return unit


@pytest.mark.parametrize(
    "maintenance, min_ratio, expected_power, initial_bounds",
    [
        ([0, 1, 0], 0.1, [1, 0, 1], (1, 10)),
        ([1, 0, 0], 0.1, [0, 1, 1], (0, 0)),
        ([0, 1, 0], 1.0, [10, 0, 10], (10, 10)),
    ],
)
def test_build_nuclear_continuous_model(
    empty_model, mini_system_data, nuclear_unit,
    maintenance, min_ratio, expected_power, initial_bounds,
):
    """期初出力遵守检修和技术出力边界，检修切换允许满发与零出力互转。"""
    nuclear_unit["static"]["p_min_ratio"] = min_ratio
    nuclear_unit["timeseries"]["maintenance_t"] = maintenance
    zone = mini_system_data["zones"][0]
    cost = build_nuclear(empty_model, zone, mini_system_data)
    P = empty_model.get_var("P_nuc")
    u = empty_model.get_var("u_nuc")
    P_init = empty_model.get_var("P_nuc_init")

    assert len(P) == len(u) == 3
    assert len(P_init) == 1
    assert P_init[("N1",)].vtype == "C"
    assert all(var.vtype == "C" for var in u.values())
    assert not empty_model.get_binary_var_names()

    empty_model.set_objective(cost)
    assert empty_model.solve({"OutputFlag": 0}) == "OPTIMAL"
    assert [empty_model.get_value(u["N1", t]) for t in range(3)] == pytest.approx([1 - m for m in maintenance])
    assert [empty_model.get_value(P["N1", t]) for t in range(3)] == pytest.approx(expected_power)
    initial_power = empty_model.get_value(P_init[("N1",)])
    assert initial_bounds[0] - 1e-8 <= initial_power <= initial_bounds[1] + 1e-8


@pytest.mark.parametrize("sense, expected_power", [("minimize", 4.5), ("maximize", 6.0)])
def test_nuclear_first_period_ramp(empty_model, mini_system_data, nuclear_unit, sense, expected_power):
    """固定期初出力后，分别求首时段可达的最小和最大出力。"""
    mini_system_data["system"]["timestep_h"] = 0.5
    nuclear_unit["static"]["ramp_down_wan_kw_per_h"] = 1.0
    build_nuclear(empty_model, mini_system_data["zones"][0], mini_system_data)

    initial_power = empty_model.get_var("P_nuc_init")[("N1",)]
    first_power = empty_model.get_var("P_nuc")["N1", 0]
    empty_model.fix(initial_power, 5.0)
    empty_model.set_objective(first_power, sense=sense)

    assert empty_model.solve({"OutputFlag": 0}) == "OPTIMAL"
    assert empty_model.get_value(first_power) == pytest.approx(expected_power)
