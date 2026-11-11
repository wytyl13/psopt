"""风电、光伏出力模型测试。"""

import copy

import pytest

from src.data.validator import DataValidationError, DataValidator
from src.models.renewable import build_renewable
from src.models.system import build_system_constraints
from tests.models.peer_mock import make_mini_system_data


@pytest.fixture
def mini_system_data():
    """极简 Mock（协作者口径，盖住 conftest 的真实数据夹具）。"""
    return make_mini_system_data()


def _add_renewable_data(data):
    zone = data["zones"][0]
    zone["wind"]["farms"] = [{
        "uid": "W1",
        "p_nom_wan_kw": 10.0,
        "static": {
            "om_wan_yuan_per_wan_kw_year": 2.0,
            "curtail_penalty_wan_yuan_per_wan_kwh": 3.0,
        },
        "timeseries": {"available_t": [2.0, 4.0, 6.0]},
    }]
    zone["pv"]["farms"] = [{
        "uid": "PV1",
        "p_nom_wan_kw": 20.0,
        "static": {
            "om_wan_yuan_per_wan_kw_year": 1.0,
            "curtail_penalty_wan_yuan_per_wan_kwh": 4.0,
        },
        "timeseries": {"available_t": [0.0, 5.0, 10.0]},
    }]
    return zone


@pytest.mark.parametrize("reference_hours, expected_cost", [(None, 88.0), (3.0, 68.0)])
def test_build_renewable_uses_available_power_and_timestep(
    empty_model, mini_system_data, reference_hours, expected_cost
):
    data = copy.deepcopy(mini_system_data)
    data["system"]["timestep_h"] = 0.5
    if reference_hours is not None:
        data["system"]["static"]["fixed_cost_reference_hours"] = reference_hours
    zone = _add_renewable_data(data)

    DataValidator(data, models=["renewable"]).validate()
    cost = build_renewable(empty_model, zone, data)

    for name in ("P_wind_act", "P_pv_act"):
        for var in empty_model.get_var(name).values():
            empty_model.add_constr(var == 0)

    empty_model.set_objective(cost)
    assert empty_model.solve() == "OPTIMAL"

    assert empty_model.solver.model.ObjVal == pytest.approx(expected_cost)
    assert empty_model.get_value(empty_model.get_var("P_wind_curt")[("W1", 2)]) == pytest.approx(6.0)
    assert empty_model.get_value(empty_model.get_var("P_pv_curt")[("PV1", 2)]) == pytest.approx(10.0)


def test_validator_rejects_available_power_above_capacity(mini_system_data):
    data = copy.deepcopy(mini_system_data)
    zone = _add_renewable_data(data)
    zone["wind"]["farms"][0]["timeseries"]["available_t"][1] = 10.1

    with pytest.raises(DataValidationError, match="超过装机容量"):
        DataValidator(data, models=["renewable"]).validate()


def test_renewable_uid_must_be_unique_across_zones(mini_system_data):
    zone = _add_renewable_data(mini_system_data)
    mini_system_data["zones"].append({**zone, "zone_id": "Z2"})

    with pytest.raises(DataValidationError, match="场站 uid 重复"):
        DataValidator(mini_system_data, models=["renewable"]).validate()


def test_utilization_aggregates_province_and_friendly_station(empty_model, mini_system_data):
    data = mini_system_data
    data["system"]["static"].update(
        enable_re_utilization=True,
        re_utilization_target=0.99,
        re_utilization_period_target=0.5,
    )
    west = _add_renewable_data(data)
    west["province_id"] = "P1"
    west["coal"]["units"] = []
    west["pv"]["farms"] = []
    east = copy.deepcopy(west)
    east["zone_id"] = "Z2"
    east["wind"]["farms"][0]["uid"] = "W2"
    data["zones"].append(east)
    east["re_integrated"]["stations"] = [{
        "uid": "FR1",
        "wind": {"available_t": [2.0] * 3},
        "pv": {"available_t": [1.0] * 3},
    }]

    # 独立验证系统接线，友好电站的弃电变量由设备模型提供。
    for resource in ("wind", "pv"):
        empty_model.add_var(f"P_fr_{resource}_curt", index_set=[("FR1", t) for t in range(3)])
    build_renewable(empty_model, west, data)
    build_renewable(empty_model, east, data)
    build_system_constraints(empty_model, data, data)

    solver_model = empty_model.solver.model
    solver_model.update()
    constraint = solver_model.getConstrByName("re_utilization_P1")
    assert constraint.RHS == pytest.approx(0.5 * (12 + 12 + 6 + 3))
    row = solver_model.getRow(constraint)
    assert {row.getVar(i).VarName for i in range(row.size())} == {
        f"{name}_{uid}_{t}"
        for name, uid in (("P_wind_curt", "W1"), ("P_wind_curt", "W2"),
                          ("P_fr_wind_curt", "FR1"), ("P_fr_pv_curt", "FR1"))
        for t in range(3)
    }
    assert solver_model.getConstrByName("re_utilization_Z1") is None
    assert solver_model.getConstrByName("re_utilization_Z2") is None


@pytest.mark.parametrize("enabled, expected_rhs", [(False, None), (True, 0.25), (None, 0.25)])
def test_utilization_switch_and_annual_target(empty_model, enabled, expected_rhs):
    T = 8760
    data = {"system": {"year": 2030, "periods": T, "timestep_h": 1, "static": {
        "re_utilization_target": 0.75,
        "re_utilization_period_target": 0.5,
    }}}
    if enabled is not None:
        data["system"]["static"]["enable_re_utilization"] = enabled
    zone = {"zone_id": "Z1", "pv": {"farms": [{
        "uid": "PV1", "timeseries": {"available_t": [1.0] + [0.0] * (T - 1)},
    }]}}
    data["zones"] = [zone]
    empty_model.add_var("P_pv_curt", index_set=[("PV1", t) for t in range(T)])
    build_system_constraints(empty_model, data, data)

    solver_model = empty_model.solver.model
    solver_model.update()
    if expected_rhs is None:
        assert solver_model.NumConstrs == 0
    else:
        assert solver_model.getConstrByName("re_utilization_Z1").RHS == pytest.approx(expected_rhs)

# 对方原版另有 test_reporter_groups_wind_dispatch_by_type_and_zone 测
# Reporter._renewable_dispatch（风电按 onshore/offshore 分组出报表）；
# 我方 reporter 未引入该方法（2026-11-10 第 5 步定案），该测试未随迁。
