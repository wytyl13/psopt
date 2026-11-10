# psopt: 电力系统生产模拟优化工具

## 项目简介

`psopt` 是一套基于 Python 3.10 的电力系统时序生产模拟优化框架，严格对应《大区域电力系统综合运行成本优化模型》PDF 的数学建模要求。
支持煤、气、核、水、风、光、光热、一体化、电池、抽蓄、氢储能、CAES、需求响应、备用与碳排放约束，内置 5 阶段求解策略以应对 8760 小时全量 MILP 的求解困难。

## 目录结构

```
psopt/
├── main.py                          # 主入口：串联数据加载、5阶段求解、结果输出
├── requirements.txt                 # 依赖包清单 (gurobipy, numpy, pandas 等)
├── README.md                        # 项目说明文档（如何安装、运行、新增设备）
│
├── docs/                            # 文档目录
│   ├── schemas/
│   │   └── psopt_data_v1.0.jsonc    # 已锁定的数据契约文件
│   └── design/
│       ├── core_modeling.md         # 核心代数建模类设计说明
│       ├── data_contract.md         # 数据契约字段与 PDF 公式映射说明
│       └── simulation_strategy.md   # 5阶段与滚动窗口策略说明
│
├── examples/                        # 示例数据
│   └── hainan_2030.jsonc            # 海南单节点 8760 实例数据
│
├── src/
│   ├── __init__.py
│   │
│   ├── core/                        # 【1】底层代数建模抽象层
│   │   ├── __init__.py
│   │   ├── env.py                   # 环境上下文
│   │   ├── var.py                   # 变量类
│   │   ├── expr.py                  # 表达式类 (运算符重载)
│   │   ├── constr.py                # 约束类
│   │   └── model.py                 # 模型容器 (add_var, add_constr, solve 等)
│   │
│   ├── solver/                      # 【2】多求解器适配层
│   │   ├── __init__.py
│   │   ├── base.py                  # 抽象基类
│   │   ├── gurobi_adapter.py        # Gurobi 适配器
│   │   ├── cplex_adapter.py         # CPLEX 适配器 (预留)
│   │   └── copt_adapter.py          # COPT 适配器 (预留)
│   │
│   ├── data/                        # 【3】数据编译层
│   │   ├── __init__.py
│   │   ├── contract.py              # TypedDict 数据契约定义
│   │   ├── loader.py                # JSONC 读取与清洗
│   │   ├── defaults.yaml            # 工程缺省参数库 (如煤电默认爬坡率)
│   │   ├── interpolation.py         # 288/24 -> 8760 插值算法
│   │   └── compiler.py              # 编译中枢，生成供建模层直接使用的 SystemData
│   │
│   ├── models/                      # 【4】物理模型构建层
│   │   ├── __init__.py
│   │   ├── objective.py             # 目标函数组装
│   │   ├── coal.py                  # 煤电
│   │   ├── gas.py                   # 气电
│   │   ├── nuclear.py               # 核电
│   │   ├── biomass.py               # 生物质
│   │   ├── hydro.py                 # 常规水电 (ror / res)
│   │   ├── renewable.py             # 风电、光伏
│   │   ├── csp.py                   # 光热
│   │   ├── re_integrated.py         # 新能源一体化 (风光储/风光抽)
│   │   ├── storage.py               # 电池、抽蓄、氢、CAES
│   │   ├── load.py                  # 负荷与需求响应
│   │   ├── network.py               # 拓扑网络 (节点平衡、省间)
│   │   └── system.py                # 系统级 (碳排放、备用)
│   │
│   ├── simulation/                  # 【5】求解策略层 (5阶段)
│   │   ├── __init__.py
│   │   ├── rolling_window.py        # 滚动窗口切片与边界传递
│   │   └── strategy.py              # 5阶段求解总控
│   │  
│   └── solution/                    # 【6】结果处理层
│       ├── __init__.py
│       ├── extractor.py             # 变量提取
│       ├── validator.py             # 物理约束校验
│       └── reporter.py              # 报表生成
│
└── tests/                           # 测试层
    ├── conftest.py                  # 全局 Mock 数据
    ├── core/
    │   ├── test_var.py
    │   ├── test_expr.py
    │   └── test_model.py
    ├── solver/
    │   └── test_gurobi_adapter.py
    ├── data/
    │   ├── test_contract.py
    │   ├── test_interpolation.py
    │   └── test_compiler.py
    ├── models/
    │   ├── test_coal.py
    │   ├── test_hydro.py
    │   ├── test_storage.py
    │   └── test_network.py
    ├── simulation/
    │   ├── test_rolling_window.py
    │   └── test_strategy.py
    └── solution/
        └── test_validator.py
```

## 安装依赖

```bash
pip install gurobipy numpy pandas pyyaml openpyxl pytest
or
pip install -r requirements.txt
```

Gurobi 需单独配置许可证。

### 运行

```bash
python main.py
```

全系统脚本（构建全部模块，三种模式）：

```bash
python scripts/run_full.py --mode solve --horizon 336 --win 336 --step 168 --mip-gap 0.05 --solver gurobi   # 模式 A：五阶段求解，每窗解全年（首次建议短跑验证）
python scripts/run_full.py --mode solve --horizon 720 --win 336 --step 168 --mip-gap 0.05 --solver gurobi
python scripts/run_full.py --mode solve                                     # 模式 A 全年 8760，耗时长
python scripts/run_full.py --mode trunc --horizon 8760                      # 模式 B：截断窗口求解，全年 8760 用，断点可续
python scripts/run_full.py --mode trunc --horizon 8760 --trunc-win 72 --trunc-step 48 --trunc-lookahead 72 --trunc-back 24 --trunc-gap 0.015 --trunc-repair 12   # 可选：窗口参数（此即默认值）
python scripts/run_full.py --mode trunc --horizon 8760 --no-resume          # 可选：忽略断点从头算（断点在 checkpoints/trunc_{T}h.npz）
python scripts/run_full.py --mode lp --horizon 720                          # 导出 LP 文件
python scripts/run_full.py --mode solve --mip-gap 0.01 --solver copt        # 可选：MILP 容差（默认 0.05）、求解器（默认 gurobi；trunc 仅支持 gurobi）
```

求解器日志实时写入 `output/solve_*.log`，不打印终端（COPT 例外，终端无法静默）。

gap 参数生效范围（两模式的 LP 阶段均无 gap 概念，求到最优）：

| 参数                          | 生效的 MILP 求解                                          | 不生效                                                       |
| ----------------------------- | --------------------------------------------------------- | ------------------------------------------------------------ |
| `--mip-gap`（solve 模式）   | 阶段 2 滚动窗口 MILP、阶段 4 热点重优化 MILP              | 阶段 1/3/5 为纯 LP                                           |
| `--trunc-gap`（trunc 模式） | 检修阶段 MILP、滚动窗口子模型 MILP、切负荷修复子模型 MILP | 全周期 LP 两处为纯 LP；`--mip-gap` 在 trunc 模式下不起作用 |

trunc 结束时报的 `gap_bound =（最终目标 − LP 下界）/ 最终目标` 是计算值（衡量整条流程离理论最优的距离），不是求解器设置。

求解耗时基准（2026-11-07；模型规模 336h/720h：变量 105900，二进制 48048，约束 175367）：

| 求解器 | gap | 求解周期 | 第二阶段滑动窗口大小 | 第二阶段滑动步长 |                                                                求解时长                                                                |
| :----: | :--: | :------: | :------------------: | :--------------: | :------------------------------------------------------------------------------------------------------------------------------------: |
| gurobi | 0.05 |   336h   |         336         |       168       |                    总：54.8s，阶段1：4.6s，阶段2：窗口1/1 35.2s（gap 0.03%），阶段3：2.2s，阶段4：0.0s，阶段5：1.2s                    |
|  copt  | 0.05 |   336h   |         336         |       168       |                   总：140.9s，阶段1：28.1s，阶段2：窗口1/1 77.0s（gap 4.60%），阶段3：2.3s，阶段4：0.0s，阶段5：1.7s                   |
| gurobi | 0.05 |   720h   |         336         |       168       |    总：249.8s，阶段1：10.5s，阶段2：窗口1/4 49.8s 窗口2/4 70.7s 窗口3/4 41.4s 窗口 4/4 34.4s 阶段3：2.6s，阶段4：0.0s，阶段5：2.3s    |
|  copt  | 0.05 |   720h   |         336         |       168       | 总：小时级，阶段1：131.0s，阶段2：窗口1/4 分钟级 窗口2/4 分钟级 窗口3/4 分钟级 窗口 4/4 34.4s阶段3：分钟级，阶段4：0.0s，阶段5：分钟级 |
| gurobi | 0.05 |  8760h  |         336         |       168       |   总：249.8s，阶段1：2902.4s，阶段2：窗口1/4 49.8s 窗口2/4 70.7s 窗口3/4 41.4s 窗口 4/4 34.4s 阶段3：2.6s，阶段4：0.0s，阶段5：2.3s   |
|  copt  | 0.05 |   720h   |         336         |       168       | 总：小时级，阶段1：小时级，阶段2：窗口1/4 小时级 窗口2/4 小时级 窗口3/4 小时级 窗口 4/4 34.4s阶段3：小时级，阶段4：0.0s，阶段5：小时级 |

## 数据契约

数据以 JSONC（JSON with comments）形式组织，结构详见 `docs/schemas/psopt_data_v1.0.jsonc`。
字段定义与类型提示在 `src/data/contract.py` 中维护。

## 求解流程

1. **阶段 1**：LP 体检，快速判断可行性。
2. **阶段 2**：336h 窗口 / 168h 步长的滚动 MILP，生成全年启停框架。
3. **阶段 3**：固定启停，求全年 LP。
4. **阶段 4**：放开热点时段的整数变量局部重优化。
5. **阶段 5**：全年 LP 终检 + 物理校验 + 报表输出。

## 已知注意事项

- `models/load.py` 与 `models/network.py` 中 `actual_load` 和 `P_shed` 的索引方式为 `(t,)`，使用时请写 `var[(t,)]`，切勿写 `var[t]`。
- `simulation/strategy.py` 当前以煤电变量为例演示阶段间变量状态传递，若要覆盖全部启停变量（气电、核电、光热汽轮机等），需在 `stage2`、`stage3`、`stage4` 中扩展遍历列表。
