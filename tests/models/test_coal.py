# tests/models/test_coal.py
"""
测试煤电约束构建逻辑。
"""
from src.models.coal import build_coal

def test_build_coal(empty_model, mini_system_data):
    """利用全局夹具测试煤电建模。"""
    zone = mini_system_data["zones"][0]
    
    # 调用建模函数
    cost_expr = build_coal(empty_model, zone, mini_system_data)
    
    # 验证是否生成了成本表达式
    assert cost_expr is not None
    
    # 验证模型中是否注册了变量 (3个时段，1台机组)
    P_coal = empty_model.get_var("P_coal")
    assert len(P_coal) == 3 # 3个时段
    
    # 验证约束是否添加成功
    assert len(empty_model._constrs) > 0
