# tests/core/test_expr.py
"""
测试 Expr 和 Var 的代数运算。
"""
import pytest

def test_var_arithmetic(empty_model):
    x = empty_model.add_var("x", lb=0, ub=10)
    y = empty_model.add_var("y", lb=0, ub=10)
    
    # 测试加减乘除
    expr1 = x + y
    expr2 = 2 * x - y
    expr3 = x * 0.5
    
    # 测试比较
    constr1 = x <= 5
    constr2 = x + y >= 10
    constr3 = x - y == 0
    
    # 验证它们是底层求解器支持的对象
    assert expr1._solver_object is not None
    assert constr1.sense == "<="
