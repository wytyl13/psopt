# tests/solver/test_gurobi_adapter.py
"""测试 Gurobi 适配器的底层方法。"""
from src.solver.gurobi_solver import GurobiAdapter

def test_adapter_add_and_solve():
    solver = GurobiAdapter()
    # Math: 0 \le x \le 10 \quad (x \in \mathbb{R})
    x = solver.add_var("x", 0.0, 10.0, 'C')
    
    # 直接使用底层对象构建表达式
    # Math: x \ge 4.0
    solver.add_constr(x, ">=", 4.0, "c1")
    
    # Math: \min x
    solver.set_objective(x, "minimize")
    
    status = solver.solve()
    assert status == "OPTIMAL"
    assert abs(solver.get_value(x) - 4.0) < 1e-6
