# tests/core/test_var.py
"""测试 Model 层的变量固定与取值接口。"""

def test_var_fix_and_get_value(empty_model):
    """测试变量固定、解除固定及数值读取。"""
    x = empty_model.add_var("x", lb=0.0, ub=10.0, vtype='C')

    # 固定变量并求解（目标为 x，应停在固定值上）
    empty_model.set_objective(x)
    empty_model.fix(x, 5.0)
    empty_model.solve()
    assert abs(empty_model.get_value(x) - 5.0) < 1e-6

    # 解除固定后恢复原始上下界，最小化 x 回到下界 0
    empty_model.unfix(x)
    empty_model.solve()
    assert abs(empty_model.get_value(x) - 0.0) < 1e-6
