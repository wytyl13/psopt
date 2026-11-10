# tests/models/test_hydro.py
"""测试常规水电模型构建。"""
from src.models.hydro import build_hydro
from tests.conftest import N

def test_build_hydro_res(empty_model, mini_system_data):
    """真实数据上测试水电建模（库容式含周期电量约束，径流式含强迫出力）。"""
    zone = mini_system_data["zones"][0]

    cost = build_hydro(empty_model, zone, mini_system_data)
    assert cost is not None

    n = len(zone["hydro"]["units"])
    P_hydro = empty_model.get_var("P_hydro")
    assert len(P_hydro) == n * N
