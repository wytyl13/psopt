# tests/models/test_hydro.py
"""测试常规水电模型构建。"""
from src.models.hydro import build_hydro

def test_build_hydro_res(empty_model, mini_system_data):
    """测试库容式水电（包含周期电量约束）。"""
    zone = mini_system_data["zones"][0]
    zone["hydro"]["units"] = [{
        "uid": "H1",
        "type": "res",
        "p_nom_wan_kw": 10.0,
        "static": {
            "fom_wan_yuan_per_wan_kw_year": 1.0,
            "regulation_period": "month",
            "curtail_water_penalty_wan_yuan_per_wan_kwh": 0.1,
            "can_provide_hot_reserve": True
        },
        "timeseries": {
            "forced_output_wan_kw_t": [1.0, 1.0, 1.0],
            "expected_output_wan_kw_t": [10.0, 10.0, 10.0],
            "maintenance_t": [0, 0, 0],
            "period_energy_wan_kwh": [50.0] # 一个周期
        }
    }]
    
    cost = build_hydro(empty_model, zone, mini_system_data)
    assert cost is not None
    # 验证弃水变量是否成功创建
    E_curt = empty_model.get_var("E_hydro_curt_H1")
    assert len(E_curt) == 1
