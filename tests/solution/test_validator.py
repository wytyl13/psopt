# tests/solution/test_validator.py
"""测试物理校验器。"""
from src.solution.validator import SolutionValidator

def test_validator_catch_soc_error(mini_system_data):
    """构造一个 SOC 越限的解，测试是否能被捕获。"""
    # 这里需要预先在 mini_system_data 中挂载电池，为了简化测试，直接构造假解
    sol_data = {
        "E_bat": {("B1", 0): 100.0, ("B1", 1): 100.0, ("B1", 2): 100.0} # 远超 SOC 上限
    }
    
    # 给数据挂载电池
    mini_system_data["zones"][0]["battery"]["units"] = [{
        "uid": "B1", "energy_wan_kwh": 10.0, 
        "static": {"soc_min": 0.1, "soc_max": 0.9}
    }]
    
    validator = SolutionValidator(mini_system_data, sol_data)
    ok = validator.run_all_checks()
    assert not ok # 必须报错
    assert any("SOC" in err for err in validator.errors)
