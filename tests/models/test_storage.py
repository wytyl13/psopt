# tests/models/test_storage.py
"""测试储能模型构建。"""
import pytest

from src.data.validator import DataValidationError, DataValidator
from src.models.storage import build_storage
from tests.models.peer_mock import make_mini_system_data


@pytest.fixture
def mini_system_data():
    """极简 Mock（协作者口径，盖住 conftest 的真实数据夹具）。"""
    return make_mini_system_data()


@pytest.fixture
def battery_data(mini_system_data):
    mini_system_data["system"]["static"]["fixed_cost_reference_hours"] = 12
    zone = mini_system_data["zones"][0]
    zone["battery"]["units"] = [{
        "uid": "B1",
        "power_wan_kw": 5.0,
        "energy_wan_kwh": 10.0,
        "static": {
            "eta_charge": 0.8, "eta_discharge": 0.9, "self_discharge_per_h": 0.05,
            "soc_min": 0.1, "soc_max": 0.9,
            "capex_power_wan_yuan_per_wan_kw": 20.0, "capex_energy_wan_yuan_per_wan_kwh": 10.0,
            "om_ratio_per_year": 0.1, "reserve_duration_h": 2.0,
        },
    }]
    return mini_system_data


def test_build_battery(empty_model, battery_data):
    """核对 MATLAB 的库存递推、备用时长及仅含固定运维的目标。"""
    DataValidator(battery_data, models=["battery"]).validate()
    cost = build_storage(empty_model, battery_data["zones"][0], battery_data)
    empty_model.set_objective(cost)
    E = empty_model.get_var("E_bat")
    P_c = empty_model.get_var("P_bat_c")
    P_d = empty_model.get_var("P_bat_d")
    R_hot = empty_model.get_var("R_bat_hot")
    assert set(E) == {("B1", k) for k in range(4)}
    assert empty_model.get_binary_var_names() == ["u_bat_c"]
    assert len(empty_model.get_var("u_bat_c")) == 3
    assert empty_model.num_vars == 16
    assert empty_model.num_constrs == 24

    # 固定期初库存和前两个时段的功率，末时段放电由 E[3] = E[0] 确定。
    empty_model.fix(E["B1", 0], 4.0)
    for t, charge in enumerate((2.0, 0.0, 0.0)):
        empty_model.fix(P_c["B1", t], charge)
    empty_model.fix(P_d["B1", 0], 0.0)
    empty_model.fix(P_d["B1", 1], 0.0)
    assert empty_model.solve() == "OPTIMAL"
    assert [empty_model.get_value(E["B1", k]) for k in range(4)] == pytest.approx([4.0, 5.4, 5.13, 4.0])
    assert empty_model.get_value(P_d["B1", 2]) == pytest.approx(0.78615)
    # 年固定运维 20 万元，3 小时 / 12 小时，期内固定费 5 万元。
    solver_model = empty_model.solver.model
    assert solver_model.ObjVal == pytest.approx(5.0)
    assert all(var.Obj == 0.0 for var in solver_model.getVars())

    # 充电时禁止备用，待机时备用按时段末库存和 2 小时持续时间校核。
    empty_model.set_objective(R_hot["B1", 0] + R_hot["B1", 1], sense="maximize")
    assert empty_model.solve() == "OPTIMAL"
    assert empty_model.get_value(R_hot["B1", 0]) == pytest.approx(0.0)
    assert empty_model.get_value(R_hot["B1", 1]) == pytest.approx(0.9 * (5.13 - 1.0) / 2.0)


def test_battery_reserve_duration_required_when_enabled(empty_model, battery_data):
    """默认启用备用，显式禁用时可省略时长。"""
    zone = battery_data["zones"][0]
    static = zone["battery"]["units"][0]["static"]
    del static["reserve_duration_h"]
    validator = DataValidator(battery_data, models=["battery"])
    with pytest.raises(DataValidationError, match="reserve_duration_h"):
        validator.validate()

    static["can_provide_hot_reserve"] = False
    validator.validate()
    build_storage(empty_model, zone, battery_data)
    reserve = empty_model.get_var("R_bat_hot")["B1", 0]
    empty_model.set_objective(reserve, sense="maximize")
    assert empty_model.solve() == "OPTIMAL"
    assert empty_model.get_value(reserve) == pytest.approx(0.0)
