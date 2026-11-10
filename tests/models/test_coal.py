# tests/models/test_coal.py
"""
测试煤电约束构建逻辑。
"""
from src.models.coal import build_coal

def test_build_coal(empty_model, mini_system_data):
    """真实数据（12 台煤电 × 24 时段）上测试煤电建模。"""
    zone = mini_system_data["zones"][0]

    # 调用建模函数
    cost_expr = build_coal(empty_model, zone, mini_system_data)

    # 验证是否生成了成本表达式
    assert cost_expr is not None

    # 验证变量组：出力 12 台 × 24 时段；初态决策变量每台 1 个
    n = len(zone["coal"]["units"])
    P_coal = empty_model.get_var("P_coal")
    assert len(P_coal) == n * 24
    assert len(empty_model.get_var("u_init_coal")) == n

    # 验证约束是否添加成功
    assert len(empty_model._constrs) > 0
