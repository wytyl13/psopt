# tests/models/test_hydro.py
"""测试常规水电模型构建。"""
import pytest

from src.data.validator import DataValidator
from src.models.hydro import build_hydro
from tests.models.peer_mock import make_mini_system_data


@pytest.fixture
def mini_system_data():
    """极简 Mock（协作者口径，盖住 conftest 的真实数据夹具）。"""
    return make_mini_system_data()


@pytest.mark.parametrize(
    ("T", "dt", "regulation", "period_hours"),
    [
        (25, 1, "day", [24, 1]),
        (13, 24, "week", [5 * 24, 7 * 24, 24]),
        (365, 24, "season", [59 * 24, 92 * 24, 92 * 24, 91 * 24, 31 * 24]),
    ],
)
def test_build_hydro_res(empty_model, mini_system_data, T, dt, regulation, period_hours):
    """校验周期边界和周期电量预算，周从周日开始，季节从 3、6、9、12 月开始。"""
    mini_system_data["system"]["periods"] = T
    mini_system_data["system"]["timestep_h"] = dt
    zone = mini_system_data["zones"][0]
    zone["hydro"]["units"] = [{
        "uid": "H1",
        "type": "res",
        "p_nom_wan_kw": 10.0,
        "static": {
            "fom_wan_yuan_per_wan_kw_year": 1.0,
            "regulation_period": regulation,
            "curtail_water_penalty_wan_yuan_per_wan_kwh": 0.1,
            "can_provide_hot_reserve": True
        },
        "timeseries": {
            "forced_output_wan_kw_t": [1.0] * T,
            "avg_output_wan_kw_t": [2.0] * T,
            "expected_output_wan_kw_t": [10.0] * T,
        }
    }]

    cost = build_hydro(empty_model, zone, mini_system_data)
    assert cost is not None
    assert len(empty_model.get_var("E_hydro_curt_H1")) == len(period_hours)
    solver_model = empty_model.solver.model
    solver_model.update()
    for s, hours in enumerate(period_hours):
        assert solver_model.getConstrByName(f"hydro_res_balance_H1_{s}").RHS == pytest.approx(2.0 * hours)

    P = empty_model.get_var("P_hydro")
    R = empty_model.get_var("R_hydro")
    empty_model.set_objective(sum(P["H1", t] + R["H1", t] for t in range(T)), sense="maximize")
    assert empty_model.solve() == "OPTIMAL"
    total_power = sum(empty_model.get_value(P["H1", t]) + empty_model.get_value(R["H1", t]) for t in range(T))
    assert total_power * dt == pytest.approx(2.0 * T * dt)


@pytest.mark.parametrize(("can_reserve", "expected_reserve"), [(False, 0.0), (True, 2.0)])
def test_hydro_reserve_capacity(empty_model, mini_system_data, can_reserve, expected_reserve):
    """即使预想出力和周期电量充足，热备用仍受额定容量及能力标志限制。"""
    zone = mini_system_data["zones"][0]
    zone["hydro"]["units"] = [{
        "uid": "H1",
        "type": "res",
        "p_nom_wan_kw": 2.0,
        "static": {
            "fom_wan_yuan_per_wan_kw_year": 1.0,
            "regulation_period": "day",
            "curtail_water_penalty_wan_yuan_per_wan_kwh": 0.1,
            "can_provide_hot_reserve": can_reserve,
        },
        "timeseries": {
            "forced_output_wan_kw_t": [1.0, 1.0, 1.0],
            "avg_output_wan_kw_t": [5.0, 5.0, 5.0],
            "expected_output_wan_kw_t": [10.0, 10.0, 10.0],
        },
    }]

    build_hydro(empty_model, zone, mini_system_data)
    R = empty_model.get_var("R_hydro")
    empty_model.set_objective(sum(R["H1", t] for t in range(3)), sense="maximize")
    assert empty_model.solve() == "OPTIMAL"
    assert [empty_model.get_value(R["H1", t]) for t in range(3)] == pytest.approx([expected_reserve] * 3)


def test_hydro_ror_without_average_output(empty_model, mini_system_data):
    """径流式可只传强迫和预想出力，通过校验后按预想出力上限发电。"""
    zone = mini_system_data["zones"][0]
    zone["hydro"]["units"] = [{
        "uid": "H1",
        "type": "ror",
        "p_nom_wan_kw": 10.0,
        "static": {"fom_wan_yuan_per_wan_kw_year": 1.0},
        "timeseries": {
            "forced_output_wan_kw_t": [1.0, 1.0, 1.0],
            "expected_output_wan_kw_t": [3.0, 4.0, 5.0],
        },
    }]
    DataValidator(mini_system_data, models=["hydro"]).validate()
    build_hydro(empty_model, zone, mini_system_data)
    P = empty_model.get_var("P_hydro")
    empty_model.set_objective(sum(P.values()), sense="maximize")
    assert empty_model.solve() == "OPTIMAL"
    assert [empty_model.get_value(P["H1", t]) for t in range(3)] == pytest.approx([3.0, 4.0, 5.0])
