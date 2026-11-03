# bench_build.py — 四种方式构建同一规模模型（8 机 × 336h UC 核心），量建模时间
import time
import gurobipy as gp
from gurobipy import GRB

N, T = 8, 336
PMIN = [400, 260, 140, 150, 120, 55, 100, 90]
PMAX = [1000, 660, 300, 300, 135, 135, 200, 175]

def bench(name, fn):
    t0 = time.perf_counter()
    fn()
    print(f"{name:28s} {time.perf_counter()-t0:6.2f}s")

def psopt_shell():
    from src.core.model import Model
    from src.solver.gurobi_solver import GurobiAdapter
    m = Model(solver=GurobiAdapter())
    idx = [(i, t) for i in range(N) for t in range(T)]
    u = m.add_var("u", index_set=idx, vtype='B')
    y = m.add_var("y", index_set=idx, vtype='B')
    z = m.add_var("z", index_set=idx, vtype='B')
    P = m.add_var("P", index_set=idx, vtype='C')
    for i in range(N):
        for t in range(T):
            m.add_constr(y[i, t] + z[i, t] <= 1)
            if t > 0:
                m.add_constr(u[i, t] - u[i, t-1] == y[i, t] - z[i, t])
                m.add_constr(P[i, t] - P[i, t-1] <= PMAX[i] * y[i, t])
            m.add_constr(P[i, t] >= PMIN[i] * u[i, t])
            m.add_constr(P[i, t] <= PMAX[i] * u[i, t])

def bare_gurobipy():
    m = gp.Model(); m.Params.OutputFlag = 0
    idx = [(i, t) for i in range(N) for t in range(T)]
    u = {(i, t): m.addVar(vtype=GRB.BINARY) for i, t in idx}
    y = {(i, t): m.addVar(vtype=GRB.BINARY) for i, t in idx}
    z = {(i, t): m.addVar(vtype=GRB.BINARY) for i, t in idx}
    P = {(i, t): m.addVar() for i, t in idx}
    for i in range(N):
        for t in range(T):
            m.addConstr(y[i, t] + z[i, t] <= 1)
            if t > 0:
                m.addConstr(u[i, t] - u[i, t-1] == y[i, t] - z[i, t])
                m.addConstr(P[i, t] - P[i, t-1] <= PMAX[i] * y[i, t])
            m.addConstr(P[i, t] >= PMIN[i] * u[i, t])
            m.addConstr(P[i, t] <= PMAX[i] * u[i, t])

def vectorized_gurobipy():
    m = gp.Model(); m.Params.OutputFlag = 0
    u = m.addMVar((N, T), vtype=GRB.BINARY)
    y = m.addMVar((N, T), vtype=GRB.BINARY)
    z = m.addMVar((N, T), vtype=GRB.BINARY)
    P = m.addMVar((N, T))
    m.addConstr(y + z <= 1)
    m.addConstr(u[:, 1:] - u[:, :-1] == y[:, 1:] - z[:, 1:])
    m.addConstr(P[:, 1:] - P[:, :-1] <= PMX @ y[:, 1:])
    m.addConstr(P >= PMN @ u)
    m.addConstr(P <= PMX @ u)

PMN = None; PMX = None

def pyomo_build():
    import pyomo.environ as pyo
    m = pyo.ConcreteModel()
    m.I = pyo.RangeSet(0, N-1); m.T = pyo.RangeSet(0, T-1)
    m.u = pyo.Var(m.I, m.T, domain=pyo.Binary)
    m.y = pyo.Var(m.I, m.T, domain=pyo.Binary)
    m.z = pyo.Var(m.I, m.T, domain=pyo.Binary)
    m.P = pyo.Var(m.I, m.T, domain=pyo.NonNegativeReals)
    m.c = pyo.ConstraintList()
    for i in m.I:
        for t in m.T:
            m.c.add(m.y[i, t] + m.z[i, t] <= 1)
            if t > 0:
                m.c.add(m.u[i, t] - m.u[i, t-1] == m.y[i, t] - m.z[i, t])
                m.c.add(m.P[i, t] - m.P[i, t-1] <= PMAX[i] * m.y[i, t])
            m.c.add(m.P[i, t] >= PMIN[i] * m.u[i, t])
            m.c.add(m.P[i, t] <= PMAX[i] * m.u[i, t])

import numpy as np
PMN = np.diag(PMIN); PMX = np.diag(PMAX)

if __name__ == "__main__":
    bench("psopt 壳 (gurobipy)", psopt_shell)
    bench("裸 gurobipy 标量循环", bare_gurobipy)
    bench("gurobipy MVar 向量化", vectorized_gurobipy)
    bench("Pyomo", pyomo_build)
