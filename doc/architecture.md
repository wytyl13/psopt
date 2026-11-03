# psopt 核心架构

## 分层总览

```mermaid
flowchart TD
    subgraph L1["建模层 src/models/"]
        B["build_coal / build_hydro / ...<br/>写物理约束，只见 Var / Expr / Constr / Model"]
    end
    subgraph L2["代数层 src/core/"]
        M["Model — 总控：登记变量、翻译约束、转发求解"]
        V["Var(Expr) — 变量，Expr 的子类"]
        E["Expr — 表达式，运算符重载，包着 _solver_object"]
        C["Constr — 约束壳，Expr 比较运算的产物"]
        N["Env — 占位（只有 name / strict_mode，没人用）"]
    end
    subgraph L3["适配层 src/solver/"]
        BS["BaseSolver(ABC) — 契约：6 个抽象方法"]
        G["GurobiAdapter"]
        CP["CplexAdapter"]
        CO["CoptAdapter"]
    end
    subgraph L4["厂商库"]
        GP["gurobipy / cplex / copt<br/>真正的变量、约束、求解都住在这些库里"]
    end

    L1 -->|"调 Model 的方法"| M
    M --> V
    M --> C
    V -->|"继承"| E
    C --> E
    M -->|"只依赖抽象接口"| BS
    BS --> G & CP & CO
    G & CP & CO --> GP
```

## 一条约束的旅程

```mermaid
flowchart LR
    A["P[uid,t] &lt;= u * p_nom<br/>建模层：两个 Var"] --> B["Expr.__le__<br/>→ Constr(lhs, sense, rhs)"]
    B --> C["model.add_constr()<br/>拆包 _solver_object"]
    C --> D["GurobiAdapter.add_constr()<br/>适配层翻译"]
    D --> E["gurobipy.Model.addConstr()<br/>约束真正落地"]
```

## 要点

- **换求解器**：只改 `main.py` 里 `Model(solver=GurobiAdapter())` 一行，建模代码不动
- **依赖单向**：core 只 import `BaseSolver`，从不碰厂商库
- **代价**：跨层全是 `Any`，类型错误只能运行时暴露
