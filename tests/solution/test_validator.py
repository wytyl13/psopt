# tests/solution/test_validator.py
"""测试物理校验器。"""
from src.solution.validator import SolutionValidator

def test_validator_catch_soc_error(mini_system_data):
    """用真实电池机组构造一个 SOC 越限的解，测试是否能被捕获。"""
    bat = mini_system_data["zones"][0]["battery"]["units"][0]
    sol_data = {
        "E_bat": {(bat["uid"], t): 1e6 for t in range(3)} # 远超 SOC 上限（energy_wan_kwh × soc_max）
    }

    validator = SolutionValidator(mini_system_data, sol_data)
    ok = validator.run_all_checks()
    assert not ok # 必须报错
    assert any("SOC" in err for err in validator.errors)
