import copy

import pytest

from src.core.expr import Expr
from src.data.validator import DataValidationError, DataValidator
from src.models.network import build_network
from src.models.re_integrated import build_re_integrated
from tests.models.peer_mock import make_mini_system_data


@pytest.fixture
def mini_system_data():
    """极简 Mock（协作者口径，盖住 conftest 的真实数据夹具）。"""
    return make_mini_system_data()


def _station(periods):
    return {
        "uid": "FR1",
        "wind": {
            "p_nom_wan_kw": 10.0,
            "om_wan_yuan_per_wan_kw_year": 2.0,
            "curtail_penalty_wan_yuan_per_wan_kwh": 0.1,
            "available_t": [4.0] * periods,
        },
        "pv": {
            "p_nom_wan_kw": 8.0,
            "om_wan_yuan_per_wan_kw_year": 1.5,
            "curtail_penalty_wan_yuan_per_wan_kwh": 0.2,
            "available_t": [2.0] * periods,
        },
        "battery": {
            "power_wan_kw": 2.0,
            "energy_wan_kwh": 4.0,
            "eta_charge": 0.95,
            "eta_discharge": 0.9,
            "self_discharge_per_h": 0.01,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "cycle_life": 1000,
            "capex_power_wan_yuan_per_wan_kw": 100.0,
            "capex_energy_wan_yuan_per_wan_kwh": 50.0,
            "om_ratio_per_year": 0.02,
            "replacement_factor": 0.5,
        },
        "static": {"allow_grid_charge": False},
    }


def test_re_integrated_validator_and_build(empty_model, mini_system_data):
    data = copy.deepcopy(mini_system_data)
    data["zones"][0]["re_integrated"]["stations"] = [_station(data["system"]["periods"])]

    DataValidator(data, models=["re_integrated"]).validate()
    cost = build_re_integrated(empty_model, data["zones"][0], data)
    empty_model.set_objective(cost)

    gm = empty_model.solver.model
    gm.update()
    assert isinstance(cost, Expr)
    assert gm.NumVars == 40
    assert gm.NumConstrs == 36
    initial = empty_model.get_var("E_fr_es_initial")[("FR1",)]._solver_object
    assert gm.getCoeff(gm.getConstrByName("fr_soc_bal_FR1_0"), initial) == pytest.approx(-0.99)
    assert gm.getCoeff(gm.getConstrByName("fr_soc_final_FR1"), initial) == pytest.approx(-1.0)
    # 目标常数 = (电池年运维 (100×2+50×4)×0.02=8 + 风/光固定运维 2×10+1.5×8) ×T/8760
    # （2026-11-11 同步方案 #6 折算口径；2026-11-12 电池年运维补折算，MATLAB trunc L1561-1563 四项同乘 fixedCostScale）
    T = data["system"]["periods"]
    assert gm.ObjCon == pytest.approx((8.0 + 2.0 * 10.0 + 1.5 * 8.0) * T / 8760)
    assert empty_model.get_var("P_fr_wind_curt")[("FR1", 0)]._solver_object.Obj == pytest.approx(0.1)
    assert empty_model.get_var("P_fr_es_c")[("FR1", 0)]._solver_object.Obj == pytest.approx(0.025)


@pytest.mark.parametrize("value", [None, 0, 1, "true"])
def test_re_integrated_requires_boolean_charge_mode(mini_system_data, value):
    data = copy.deepcopy(mini_system_data)
    station = _station(data["system"]["periods"])
    station["static"]["allow_grid_charge"] = value
    data["zones"][0]["re_integrated"]["stations"] = [station]

    with pytest.raises(DataValidationError, match=r"static\.allow_grid_charge 须为布尔值"):
        DataValidator(data, models=["re_integrated"]).validate()


@pytest.mark.parametrize("allow_grid_charge,expected", [(False, "INFEASIBLE"), (True, "OPTIMAL")])
def test_grid_charge_mode_in_zone_balance(empty_model, mini_system_data, allow_grid_charge, expected):
    data = mini_system_data
    zone = data["zones"][0]
    zone_id = zone["zone_id"]
    station = _station(3)
    station["static"]["allow_grid_charge"] = allow_grid_charge
    station["wind"]["available_t"] = [0.0] * 3
    station["pv"]["available_t"] = [0.0] * 3
    station["battery"].update(eta_charge=1.0, eta_discharge=1.0, self_discharge_per_h=0.0)
    zone["re_integrated"]["stations"] = [station]
    DataValidator(data, models=["re_integrated"]).validate()
    cost = build_re_integrated(empty_model, zone, data)

    # 第一个时段只有外部电源，第二个时段只能由电站放电供负荷。
    # P_shed / actual_load 用分区键 (zone_id, t)，与我方 load.py 待办③口径一致。
    uid = zone["coal"]["units"][0]["uid"]
    supply = empty_model.add_var("P_coal", index_set=[(uid, t) for t in range(3)])
    load = empty_model.add_var("actual_load", index_set=[(zone_id, t) for t in range(3)])
    empty_model.add_var("P_shed", index_set=[(zone_id, t) for t in range(3)], ub=0.0)
    for t in range(3):
        empty_model.fix(supply[uid, t], float(t == 0))
        empty_model.fix(load[(zone_id, t)], float(t == 1))
    build_network(empty_model, zone, data, data)
    empty_model.set_objective(cost)

    assert empty_model.solve() == expected
    if allow_grid_charge:
        net = empty_model.get_var("P_fr_out")
        grid = empty_model.get_var("P_fr_grid_ch")
        assert [empty_model.get_value(net["FR1", t]) for t in range(3)] == pytest.approx([-1, 1, 0])
        assert [empty_model.get_value(grid["FR1", t]) for t in range(3)] == pytest.approx([1, 0, 0])


def test_initial_inventory_can_discharge_then_recharge(empty_model, mini_system_data):
    data = mini_system_data
    zone = data["zones"][0]
    station = _station(3)
    station["wind"]["available_t"] = [0.0, 1.0, 0.0]
    station["pv"]["available_t"] = [0.0] * 3
    station["battery"].update(eta_charge=1.0, eta_discharge=1.0, self_discharge_per_h=0.0)
    zone["re_integrated"]["stations"] = [station]
    cost = build_re_integrated(empty_model, zone, data)
    empty_model.set_objective(cost)
    net = empty_model.get_var("P_fr_out")
    for t, power in enumerate([1.0, 0.0, 0.0]):
        empty_model.add_constr(net["FR1", t] == power)

    assert empty_model.solve() == "OPTIMAL"
    initial = empty_model.get_value(empty_model.get_var("E_fr_es_initial")[("FR1",)])
    energy = empty_model.get_var("E_fr_es")
    assert initial >= 1.4 - 1e-6
    assert empty_model.get_value(energy["FR1", 0]) == pytest.approx(initial - 1.0)
    assert empty_model.get_value(energy["FR1", 2]) == pytest.approx(initial)


@pytest.mark.parametrize("name,value", [
    ("om_ratio_per_year", 0.0),
    ("om_ratio_per_year", 1.0),
    ("replacement_factor", 0.0),
    ("replacement_factor", 1.0),
])
def test_re_integrated_ratio_must_be_between_zero_and_one(mini_system_data, name, value):
    data = copy.deepcopy(mini_system_data)
    station = _station(data["system"]["periods"])
    station["battery"][name] = value
    data["zones"][0]["re_integrated"]["stations"] = [station]

    with pytest.raises(DataValidationError, match="运维比例和替换系数须在"):
        DataValidator(data, models=["re_integrated"]).validate()
