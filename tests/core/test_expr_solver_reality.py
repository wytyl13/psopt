# tests/core/test_expr_solver_reality.py
"""
实证测试：Expr 透传壳在不同求解器对象下的真实行为。
- Gurobi 路径：真建模、真求解，证明壳子只对 gurobipy 有效。
- CPLEX 路径：add_var 返回 int 索引（与真实 CplexAdapter 一致），
  同一行公式静默坍缩成整数算术 —— 不报错、结果全错。
"""
import pytest
from src.core.expr import Expr
from src.core.constr import Constr

try:
    from src.solver.gurobi_solver import GurobiAdapter
    GUROBI = True
except ImportError:
    GUROBI = False


class FakeCplexIndexAdapter:
    """复刻真实 CplexAdapter.add_var 的返回值：cplex 的 int 索引。"""
    def __init__(self):
        self._n = 0
    def add_var(self, name, lb, ub, vtype):
        self._n += 1
        return self._n - 1  # cplex_adapter.py:47  return idx[0]


def test_gurobi_path_solves(tmp_path=None):
    """Gurobi 对象会 __add__ → 拼表达式 → 能真解。"""
    if not GUROBI:
        pytest.skip("未安装 gurobipy")

    solver = GurobiAdapter()
    x = solver.add_var("x", 0.0, float("inf"), "C")   # gurobipy.Var
    y = solver.add_var("y", 0.0, float("inf"), "C")

    # 用户层公式，走的是 psopt 的 Expr 重载
    e = Expr(x) + Expr(y)
    assert isinstance(e._solver_object, object)
    solver.model.addConstr(e._solver_object >= 10)
    solver.set_objective(Expr(x + 10 * y)._solver_object, "minimize")
    assert solver.solve() == "OPTIMAL"
    assert solver.get_value(x) == pytest.approx(10.0)
    assert solver.get_value(y) == pytest.approx(0.0)


def test_cplex_path_silent_garbage():
    """int 索引没有表达式语义 → 同一行公式坍缩成整数算术，无任何报错。"""
    adapter = FakeCplexIndexAdapter()
    x = adapter.add_var("x", 0.0, float("inf"), "C")  # int 0
    y = adapter.add_var("y", 0.0, float("inf"), "C")  # int 1

    e = Expr(x) + Expr(y)              # 期望是表达式 x+y
    assert e._solver_object == 1       # 实际是 0+1=1 —— 静默错算

    c = Expr(x) >= Expr(y)             # 期望是约束 x>=y
    assert isinstance(c, Constr)
    assert c.lhs._solver_object == 0 and c.rhs._solver_object == 1  # 两个裸数字
