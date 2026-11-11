"""用短周期算例核对 MATLAB 氢储能与省级备用模型。"""

from copy import deepcopy

import pytest

from src.data.validator import DataValidationError, DataValidator
from src.models import build_objective, build_storage, build_system_constraints
from src.solution.extractor import SolutionExtractor
from src.solution.validator import SolutionValidator
from tests.models.peer_mock import make_mini_system_data


@pytest.fixture
def mini_system_data():
    """极简 Mock（协作者口径，盖住 conftest 的真实数据夹具）。"""
    return make_mini_system_data()


@pytest.fixture
def hydrogen_data(mini_system_data):
    data = mini_system_data
    data["system"]["periods"] = 4
    data["system"]["static"]["fixed_cost_reference_hours"] = 12
    zone = data["zones"][0]
    zone["load"]["timeseries"]["p_load_wan_kw_t"] = [5.0] * 4
    zone["coal"]["units"] = []
    zone["hydrogen"]["units"] = [{
        "uid": "H1",
        "static": {
            "electrolyzer_power_wan_kw": 4.0,
            "electrolyzer_p_min_ratio": 0.5,
            "electrolyzer_efficiency_kg_per_wan_kwh": 100.0,
            "fuelcell_power_wan_kw": 1.25,
            "fuelcell_p_min_ratio": 0.4,
            "fuelcell_efficiency_kwh_per_kg": 100.0,
            "tank_capacity_kg": 1000.0,
            "tank_sot_min": 0.1,
            "tank_sot_max": 0.9,
            "tank_self_discharge_per_h": 0.05,
            "reserve_duration_h": 2.0,
            "fom_electrolyzer_wan_yuan_per_wan_kw_year": 3.0,
            "fom_tank_wan_yuan_per_kg_year": 0.01,
            "fom_fuelcell_wan_yuan_per_wan_kw_year": 4.0,
        },
        "timeseries": {"available_t": [1, 0, 1, 1]},
    }]
    return data


def test_hydrogen_inventory_reserve_and_fixed_cost(empty_model, hydrogen_data):
    data = hydrogen_data
    DataValidator(data, models=["hydrogen"]).validate()
    cost = build_storage(empty_model, data["zones"][0], data)
    p_el = empty_model.get_var("P_h2_el")
    p_fc = empty_model.get_var("P_h2_fc")
    h_end = empty_model.get_var("H2_tank")
    r_hot = empty_model.get_var("R_h2_hot")
    assert empty_model.get_binary_var_names() == ["u_h2_el", "u_h2_fc"]

    empty_model.fix(empty_model.get_var("H2_initial")[("H1",)], 200.0)
    for t, power in enumerate((2.0, 0.0, 0.0, 0.0)):
        empty_model.fix(p_el["H1", t], power)
    empty_model.fix(p_fc["H1", 2], 0.75)
    build_objective(empty_model, [cost])
    assert empty_model.solve() == "OPTIMAL"
    assert [empty_model.get_value(h_end["H1", t]) for t in range(4)] == pytest.approx([390, 370.5, 276.975, 200])
    assert empty_model.get_value(p_fc["H1", 3]) == pytest.approx(0.6312625)
    # C_h2_FOM = (3×4 + 0.01×1000 + 4×1.25) × 4/12 = 9 万元。
    solver = empty_model.solver.model
    assert solver.ObjVal == pytest.approx(9.0)
    assert all(var.Obj == 0 for var in solver.getVars())

    empty_model.set_objective(sum(r_hot.values()), sense="maximize")
    assert empty_model.solve() == "OPTIMAL"
    # 制氢和不可用时均无备用，后两个时段分别由发电余量和库存能量卡住。
    assert [empty_model.get_value(r_hot["H1", t]) for t in range(4)] == pytest.approx([0, 0, 0.5, 0.5])
    solution = SolutionExtractor(empty_model).extract_all()
    validator = SolutionValidator(data, solution)
    validator._check_hydrogen()
    assert not validator.errors
    solution["R_h2_hot"]["H1", 3] = 0.55
    validator._check_hydrogen()
    assert any("超出可用氢量" in message for message in validator.errors)


@pytest.mark.parametrize(
    "var_name, t, value",
    [("P_h2_el", 0, 1.0), ("P_h2_fc", 0, 0.25), ("P_h2_fc", 1, 0.75)],
)
def test_hydrogen_power_and_availability_bounds(empty_model, hydrogen_data, var_name, t, value):
    cost = build_storage(empty_model, hydrogen_data["zones"][0], hydrogen_data)
    empty_model.fix(empty_model.get_var(var_name)["H1", t], value)
    build_objective(empty_model, [cost])
    assert empty_model.solve() == "INFEASIBLE"


def test_hydrogen_requires_device_reserve_duration(hydrogen_data):
    unit = hydrogen_data["zones"][0]["hydrogen"]["units"][0]
    del unit["static"]["reserve_duration_h"]
    with pytest.raises(DataValidationError, match="reserve_duration_h"):
        DataValidator(hydrogen_data, models=["hydrogen"]).validate()


@pytest.mark.parametrize("enforce", [False, True])
def test_hydrogen_provincial_reserve_and_shortage_cost(empty_model, hydrogen_data, enforce):
    data = hydrogen_data
    data["system"]["periods"] = 3
    data["system"]["static"].update(
        reserve_start_time="2030-01-06T23:00:00",
        enforce_system_reserve=enforce,
        hot_reserve_shortage_wan_yuan_per_wan_kwh=2.0,
        cold_reserve_shortage_wan_yuan_per_wan_kwh=3.0,
    )
    west = data["zones"][0]
    west["province_id"] = "P1"
    west["load"]["timeseries"]["p_load_wan_kw_t"] = [5.0] * 3
    # 周峰值自算（D1-B）：两分区负荷逐时相加 [10,10,10]，周日 23 时起仅 1 小时到周一，
    # 周切分 [0:1]/[1:3]，两周峰均 10 → 热备 1.0、冷备 0.5 逐时。
    west["reserve_requirement"] = {
        "static": {"hot_ratio": 0.1, "cold_ratio": 0.05},
        "timeseries": {},
    }
    unit = west["hydrogen"]["units"][0]
    unit["timeseries"]["available_t"] = [1, 1, 1]
    unit["static"]["tank_self_discharge_per_h"] = 0.0
    east = deepcopy(west)
    east["zone_id"] = "Z2"
    east["hydrogen"]["units"] = []
    east["coal"]["units"] = [{"uid": "C1", "static": {}}]
    data["zones"].append(east)
    DataValidator(data, models=["hydrogen", "system"]).validate()

    storage_cost = build_storage(empty_model, west, data)
    p_el = empty_model.get_var("P_h2_el")
    p_fc = empty_model.get_var("P_h2_fc")
    empty_model.fix(empty_model.get_var("H2_initial")[("H1",)], 500)
    empty_model.fix(p_el["H1", 0], 2)
    for t in (1, 2):
        empty_model.fix(p_fc["H1", t], 1)
    # 另一分区仅提供固定的煤电备用，单独验证省级聚合和氢储能接线。
    # enforce 分组热备 = 1 − 氢贡献（0/0.25/0.25），冷备 = 0.5；非 enforce 给不足额备用。
    coal_indices = [("C1", t) for t in range(3)]
    empty_model.add_var("P_coal", index_set=coal_indices, ub=0)
    coal_hot = empty_model.add_var("R_hot_coal", index_set=coal_indices)
    coal_cold = empty_model.add_var("R_cold_coal", index_set=coal_indices)
    hot_values = (1.0, 0.75, 0.75) if enforce else (0.5, 0.5, 0.5)
    cold_values = (0.5, 0.5, 0.5) if enforce else (0.25, 0.25, 0.25)
    for t, (hot, cold) in enumerate(zip(hot_values, cold_values, strict=True)):
        empty_model.fix(coal_hot["C1", t], hot)
        empty_model.fix(coal_cold["C1", t], cold)

    reserve_cost = build_system_constraints(empty_model, data, data)
    build_objective(empty_model, [storage_cost, reserve_cost])
    assert empty_model.solve() == "OPTIMAL"
    assert set(empty_model.get_var("R_hot_shortage")) == {("P1", t) for t in range(3)}
    solution = SolutionExtractor(empty_model).extract_all()
    assert list(solution["R_h2_hot"].values()) == pytest.approx([0, 0.25, 0.25])
    assert list(solution["R_hot_shortage"].values()) == pytest.approx([0, 0, 0] if enforce else [0.5, 0.25, 0.25])
    assert list(solution["R_cold_shortage"].values()) == pytest.approx([0, 0, 0] if enforce else [0.25, 0.25, 0.25])
    # 储能 FOM 6.75；非 enforce 惩罚 = 2×1.0 + 3×0.75 = 4.25 → 11.0。
    assert empty_model.solver.model.ObjVal == pytest.approx(6.75 if enforce else 11.0)
    validator = SolutionValidator(data, solution)
    validator._check_reserve()
    assert not validator.errors
