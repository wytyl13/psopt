"""测试光热电站模型。"""

import pytest

from src.data.validator import DataValidator
from src.models.csp import build_csp
from tests.models.peer_mock import make_mini_system_data


@pytest.fixture
def mini_system_data():
    """极简 Mock（协作者口径，盖住 conftest 的真实数据夹具）。"""
    return make_mini_system_data()


def _add_csp_unit(data):
    data["system"]["static"]["fixed_cost_reference_hours"] = 12
    unit = {
        "uid": "CSP1",
        "p_nom_wan_kw": 10.0,
        "static": {
            "solar_multiple": 2.0,
            "collector_efficiency": 0.65,
            "thermal_to_power_efficiency": 0.4,
            "dni_ref_w_per_m2": 900.0,
            "tes_capacity_wan_kwh": 40.0,
            "tes_charge_max_wan_kw": 15.0,
            "tes_discharge_max_wan_kw": 15.0,
            "tes_charge_efficiency": 0.95,
            "tes_discharge_efficiency": 0.95,
            "tes_heat_loss_per_h": 0.0002,
            "tes_soc_min": 0.05,
            "tes_soc_max": 0.95,
            "turbine_p_min_ratio": 0.2,
            "ramp_up_wan_kw_per_h": 2.0,
            "ramp_down_wan_kw_per_h": 2.0,
            "startup_cost_wan_yuan": None,
            "fom_wan_yuan_per_wan_kw_year": 40.0,
            "vom_wan_yuan_per_wan_kwh": 0.02,
        },
        "timeseries": {"dni_w_per_m2_t": [0.0, 900.0, 0.0]},
    }
    data["zones"][0]["csp"]["units"] = [unit]
    return unit


def test_build_and_solve_csp(empty_model, mini_system_data):
    """光热约束可由当前 JSON 字段完整构建并求解。"""
    _add_csp_unit(mini_system_data)
    zone = mini_system_data["zones"][0]

    cost = build_csp(empty_model, zone, mini_system_data)
    empty_model.set_objective(cost)
    E0 = empty_model.get_var("E_csp_hs_initial")[("CSP1",)]
    empty_model.fix(E0, 3.0)

    assert empty_model.solve() == "OPTIMAL"
    assert len(empty_model.get_var("P_csp")) == 3
    assert empty_model.get_value(empty_model.get_var("E_csp_hs")["CSP1", 2]) == pytest.approx(3.0)


def test_csp_cost_and_validation(empty_model, mini_system_data):
    """成本仅含固定、可变运维，数据校验不依赖检修和启停成本。"""
    _add_csp_unit(mini_system_data)
    DataValidator(mini_system_data, models=["csp"]).validate()

    cost = build_csp(empty_model, mini_system_data["zones"][0], mini_system_data)
    empty_model.set_objective(cost)
    power = empty_model.get_var("P_csp")
    for t, output in enumerate([0.0, 6.0, 0.0]):
        empty_model.fix(power["CSP1", t], output)
    empty_model.fix(empty_model.get_var("P_csp_initial")[("CSP1",)], 4.0)
    assert empty_model.solve() == "OPTIMAL"
    assert empty_model.solver.model.ObjVal == pytest.approx(40 * 10 * 3 / 12 + 0.02 * 6)


@pytest.mark.parametrize(
    "initial_power, outputs, expected_status",
    [
        (0.0, [10.0, 0.0, 0.0], "OPTIMAL"),
        (5.0, [6.0, 5.0, 0.0], "OPTIMAL"),
        (5.0, [7.0, 6.0, 0.0], "INFEASIBLE"),
        (5.0, [3.0, 2.0, 0.0], "INFEASIBLE"),
        (5.0, [5.0, 7.0, 0.0], "INFEASIBLE"),
        (5.0, [5.0, 3.0, 0.0], "INFEASIBLE"),
    ],
)
def test_csp_big_m_ramps(empty_model, mini_system_data, initial_power, outputs, expected_status):
    """首时段和后续时段使用同样的正常爬坡及启停放宽规则。"""
    unit = _add_csp_unit(mini_system_data)
    unit["timeseries"]["dni_w_per_m2_t"] = [900.0, 900.0, 0.0]
    unit["static"]["ramp_up_wan_kw_per_h"] = 1.0
    unit["static"]["ramp_down_wan_kw_per_h"] = 1.0
    DataValidator(mini_system_data, models=["csp"]).validate()

    cost = build_csp(empty_model, mini_system_data["zones"][0], mini_system_data)
    empty_model.set_objective(cost)
    empty_model.fix(empty_model.get_var("P_csp_initial")[("CSP1",)], initial_power)
    power = empty_model.get_var("P_csp")
    for t, output in enumerate(outputs):
        empty_model.fix(power["CSP1", t], output)

    assert empty_model.solve() == expected_status
    if expected_status == "OPTIMAL":
        initial_status = empty_model.get_var("u_csp_initial")["CSP1", 0]
        assert empty_model.get_value(initial_status) == pytest.approx(int(initial_power > 0))


def test_csp_cannot_charge_and_discharge_simultaneously(empty_model, mini_system_data):
    _add_csp_unit(mini_system_data)
    cost = build_csp(empty_model, mini_system_data["zones"][0], mini_system_data)
    empty_model.set_objective(cost)
    empty_model.fix(empty_model.get_var("Q_csp_in")["CSP1", 1], 1.0)
    empty_model.fix(empty_model.get_var("Q_csp_out")["CSP1", 1], 1.0)

    assert empty_model.solve() == "INFEASIBLE"
