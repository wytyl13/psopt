# tests/core/test_model.py
"""
核心代数建模层的单元测试。
验证 add_var、add_constr 与底层求解器的交互是否正确。
"""

from src.core.var import Var


def test_add_scalar_var(empty_model):
    """测试添加标量变量。"""
    v = empty_model.add_var("x", lb=0.0, ub=10.0, vtype='C')
    assert isinstance(v, Var)


def test_add_indexed_var(empty_model):
    """测试添加多维变量。"""
    idx = [(i, t) for i in range(2) for t in range(3)]
    v = empty_model.add_var("P", index_set=idx, lb=0.0, ub=100.0, vtype='C')
    assert isinstance(v, dict)
    assert len(v) == 6
    assert (0, 0) in v


def test_add_constr_and_solve(empty_model):
    """测试添加约束并求解一个极简 LP。"""
    x = empty_model.add_var("x", lb=0.0, ub=10.0, vtype='C')
    empty_model.add_constr(x >= 3.0, name="c1")
    empty_model.set_objective(x, sense="minimize")
    status = empty_model.solve()
    assert status == "OPTIMAL"
    assert abs(empty_model.get_value(x) - 3.0) < 1e-6
