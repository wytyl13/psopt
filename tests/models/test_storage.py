# tests/models/test_storage.py
"""测试储能模型构建。"""
from src.models.storage import build_storage
from tests.conftest import N

def test_build_battery(empty_model, mini_system_data):
    """真实数据上测试储能（电池/抽蓄等）建模。"""
    zone = mini_system_data["zones"][0]

    cost = build_storage(empty_model, zone, mini_system_data)
    assert cost is not None

    n = len(zone["battery"]["units"])
    P_c = empty_model.get_var("P_bat_c")
    assert len(P_c) == n * N
