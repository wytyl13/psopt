# tests/data/test_validator.py
"""测试数据校验器 DataValidator。"""
import pytest
import copy
from src.data.validator import DataValidator, DataValidationError

def test_validator_pass(mini_system_data):
    """测试合法数据通过校验。"""
    validator = DataValidator(mini_system_data)
    validator.validate()  # 不应抛出异常

def test_validator_missing_field(mini_system_data):
    """测试缺失必填字段时报错。"""
    bad_data = copy.deepcopy(mini_system_data)
    # 故意删除煤电机组的爬坡率
    bad_data["zones"][0]["coal"]["units"][0]["static"]["ramp_up_wan_kw_per_h"] = None
    
    validator = DataValidator(bad_data)
    with pytest.raises(DataValidationError, match="缺少必填参数 ramp_up_wan_kw_per_h"):
        validator.validate()
