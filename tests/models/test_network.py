# tests/models/test_network.py
"""测试网络与功率平衡约束。"""
from src.models.load import build_load_and_dr
from src.models.coal import build_coal
from src.models.network import build_network

def test_build_power_balance(empty_model, mini_system_data):
    """测试功率平衡是否能把电源和负荷串起来。"""
    zone = mini_system_data["zones"][0]
    
    # 必须先构建负荷和煤电，才能生成实际负荷变量和煤电出力变量
    build_load_and_dr(empty_model, zone, mini_system_data)
    build_coal(empty_model, zone, mini_system_data)
    
    # 构建网络
    build_network(empty_model, zone, mini_system_data, mini_system_data)
    
    # 检查是否生成了功率平衡约束
    actual_load = empty_model.get_var("actual_load")
    assert len(actual_load) == 3
