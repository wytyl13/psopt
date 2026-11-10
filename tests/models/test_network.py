# tests/models/test_network.py
"""测试网络与功率平衡约束。"""
from src.models import (
    build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
    build_renewable, build_csp, build_re_integrated, build_storage,
    build_load_and_dr, build_network,
)
from tests.conftest import N

def test_build_power_balance(empty_model, mini_system_data):
    """真实数据上先建全模块再建网络（功率平衡取数名单 13 组变量，缺模块即 KeyError）。"""
    zone = mini_system_data["zones"][0]

    for fn in (build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
               build_renewable, build_csp, build_re_integrated, build_storage,
               build_load_and_dr):
        fn(empty_model, zone, mini_system_data)

    # 构建网络
    build_network(empty_model, zone, mini_system_data, mini_system_data)

    # 检查是否生成了功率平衡约束（actual_load 键 (zone_id,t)，分区数 × N）
    actual_load = empty_model.get_var("actual_load")
    assert len(actual_load) == len(mini_system_data["zones"]) * N
