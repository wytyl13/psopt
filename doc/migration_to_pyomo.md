# psopt 迁移方案

**策略**：保留原目录结构与各模块接口（build_* 签名、数据契约、五阶段流程、结果校验），删除自制代数核心 core/ 与空壳求解器适配层 solver/，改用 Pyomo；models/ 与 strategy/ 的公式逻辑不变，仅将建模 API 调用替换为 Pyomo 写法。改完后更换求解器只需改一个字符串。

## 1. src/models/ —— 13 个模块函数体重写（工作量最大）

签名、公式、循环不变；只换变量定义与约束注册两类写法。

```python
# 旧：变量定义
P = model.add_var("P_coal", index_set=[(uid, t) for uid in uids for t in range(T)],
                  lb=0.0, ub=float('inf'), vtype='C')

# 新
m.P_coal = Var(uids, range(T), domain=NonNegativeReals)
```

```python
# 旧：约束
model.add_constr(P[uid, t] <= P_max * u[uid, t], name=f"coal_pmax_{uid}_{t}")

# 新：表达式一字不改，只换注册
m.c.add(P[uid, t] <= P_max * u[uid, t])
```

```python
# 不用动：成本累加等表达式 Pyomo 原样支持
total_cost = total_cost + startup_cost * y_st[uid, t]
```

## 2. src/simulation/strategy.py —— 求解状态操作重写

五阶段流程与 rolling_window.py 不变；替换直改求解器私有属性的写法。

```python
# 旧：窗口内恢复二进制（直改 Gurobi 属性）
solver_var = var._solver_object; solver_var.VType = 'B'
# 新
var.domain = Binary

# 旧：固定启停（三行属性）
solver_var.LB = val; solver_var.UB = val; solver_var.VType = 'C'
# 新
var.fix(val)

# 旧：取值（get_value 不存在，必崩）
self.u_solution[key] = var.get_value()
# 新
self.u_solution[key] = value(var)

# 旧：整数松弛
model.relax_integers()
# 新
TransformationFactory('core.relax_integer_vars').apply(m)
```

## 3. src/core/ + src/solver/ —— 删除（9 个文件），Pyomo 替代

```python
# 旧
solver = CplexAdapter()              # 空壳，add_constr 未实现
model = Model(solver=solver)

# 新（main.py）
m = pyo.ConcreteModel()
# ... build_coal(m, zone, raw_data) 签名不变 ...
solver = pyo.SolverFactory("gurobi")   # 换 CPLEX/COPT/HiGHS 只改此字符串
solver.solve(m)
```

**其余**：extractor 小改（`get_value` → `value`）；data/、reporter、validator 不动。
