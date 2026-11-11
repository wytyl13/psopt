"""测试生物质经济启停模型。"""

import pytest

from src.models.biomass import build_biomass
from tests.models.peer_mock import make_mini_system_data


@pytest.fixture
def mini_system_data():
    """极简 Mock（协作者口径，盖住 conftest 的真实数据夹具）。"""
    return make_mini_system_data()


def test_build_biomass(empty_model, mini_system_data):
    zone = mini_system_data["zones"][0]
    zone["biomass"]["units"] = [{
        "uid": "BIO1",
        "p_nom_wan_kw": 10.0,
        "static": {
            "p_min_ratio_heating": 0.5,
            "p_min_ratio_nonheating": 0.5,
            "p_max_derate_ratio_heating": 0.2,
            "p_max_derate_ratio_nonheating": 0.2,
            "fuel_cost_wan_yuan_per_wan_kwh": 0.45,
            "fom_wan_yuan_per_wan_kw_year": 25.0,
            "annual_energy_max_yi_kwh": 100.0,
            "startup_cost_wan_yuan": 15.0,
            "shutdown_cost_wan_yuan": 5.0,
            "min_up_h": 2,
            "min_down_h": 2,
        },
        "timeseries": {"maintenance_t": [0, 0, 1]},
    }]

    cost = build_biomass(empty_model, zone, mini_system_data)
    P = empty_model.get_var("P_bio")
    u = empty_model.get_var("u_bio")
    u_init = empty_model.get_var("u_bio_init")
    y_st = empty_model.get_var("y_st_bio")
    y_sd = empty_model.get_var("y_sd_bio")

    total_output = sum(P["BIO1", t] for t in range(3))
    empty_model.set_objective(total_output, sense="maximize")
    assert empty_model.solve() == "OPTIMAL"
    assert [round(empty_model.get_value(u["BIO1", t])) for t in range(3)] == [1, 1, 0]
    assert [empty_model.get_value(P["BIO1", t]) for t in range(3)] == [8.0, 8.0, 0.0]
    # 在保持出力的条件下最小化运行成本，首时段应从期初开机状态接续。
    empty_model.add_constr(total_output == 16.0)
    empty_model.set_objective(cost, sense="minimize")
    assert empty_model.solve() == "OPTIMAL"
    assert round(empty_model.get_value(u_init["BIO1", 0])) == 1
    assert round(empty_model.get_value(y_st["BIO1", 0])) == 0
    assert round(empty_model.get_value(y_sd["BIO1", 2])) == 1
