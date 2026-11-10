# tests/models/test_gas.py
"""测试气电模型构建。"""
from src.models.gas import build_gas

def test_build_gas(empty_model, mini_system_data):
    """真实数据（19 台气电 × 24 时段）上测试气电建模。

    供热机组全年必开、约束族行数等对数级核对在 scripts/check_one.py，此处只验证构建。
    """
    zone = mini_system_data["zones"][0]

    cost = build_gas(empty_model, zone, mini_system_data)
    assert cost is not None

    n = len(zone["gas"]["units"])
    P_gas = empty_model.get_var("P_gas")
    assert len(P_gas) == n * 24 # 19 台 × 24 时段
    assert len(empty_model.get_var("u_init_gas")) == n # 初态决策变量每台 1 个
    assert len(empty_model._constrs) > 0
