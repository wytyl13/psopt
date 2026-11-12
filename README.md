# psopt: 电力系统生产模拟优化工具

## 项目简介

`psopt` 是基于 Python 3.10 的电力系统时序生产模拟优化框架，与 MATLAB 版模型（协作者）双实现对照维护。
覆盖煤、气、核、水、风、光、光热、一体化、生物质、电池、抽蓄、氢、CAES、需求响应、备用、碳排放约束，共 11 个电源/系统模块；含火电年度检修前置模型与 22 张结果图集。
两种求解模式应对 8760 小时全量 MILP：五阶段滚动（solve）与截断窗口（trunc）。

## 目录结构

```
psopt/
├── main.py                          # 直连入口：数据加载、求解、结果输出
├── run_server.py                    # API 服务启动脚本
├── requirements.txt                 # 依赖包清单
├── API.md                           # API 接口格式（冻结）
│
├── src/
│   ├── run.py                       # 算法唯一入口 run_optimization / run_maintenance_plan
│   ├── core/                        # 底层代数建模抽象（var / expr / constr / model）
│   ├── solver/                      # 求解器适配（gurobi 已用；copt / cplex 适配器）
│   ├── data/                        # 数据层（contract 契约 / loader / validator / reserve 周备用台账）
│   ├── models/                      # 11 个物理模块 + objective + maint_plan（检修前置模型）
│   ├── simulation/                  # 求解策略（strategy 五阶段 / trunc_strategy 截断窗口 / rolling_window）
│   └── solution/                    # 结果处理（extractor / validator 物理校验 / reporter 平衡表 / plotting 图集）
│
├── api/                             # FastAPI 服务层（routers / schema / server / tasks，后台线程串行求解）
├── scripts/
│   ├── run_full.py                  # CLI 主驱动：solve / trunc / lp 三模式
│   ├── run_benchmark.py             # 试验矩阵批量跑（多窗长 × 模式 × 求解器）
│   ├── plot_results.py              # 解 CSV + 原始 JSON → 22 张图
│   ├── check_one.py                 # 单模块 LP 级核对（开发用）
│   └── debug_iis.py                 # 不可行诊断（开发用）
│
├── examples/
│   ├── psopt_data_1030_已填充_标注版(1).json   # 主算例数据（真实后端数据）
│   └── maint_plan_input.json                   # 检修前置模型输入
│
├── tests/                           # pytest（core / data / models / simulation / solution / solver）
├── doc/                             # 模块对照文档、MATLAB 源码与参考
└── output/                          # 运行产物（exp/ 按时间戳归档）
```

## 安装

```bash
conda activate psopt          # 项目约定用 conda 环境
pip install -r requirements.txt
```

Gurobi 需单独配置许可证；license 串行（不可与 MATLAB 同时求解）。

## 运行

```bash
# CLI：solve / trunc / lp 三模式（求解日志实时写 log，不打印终端；COPT 例外）
python scripts/run_full.py --mode solve --horizon 336 --win 336 --step 168 --mip-gap 0.05 --solver gurobi
python scripts/run_full.py --mode trunc --horizon 8760                      # 全年截断窗口求解
python scripts/run_full.py --mode trunc --horizon 168 --trunc-win 72 --trunc-step 48 --trunc-lookahead 72 --trunc-back 24 --trunc-gap 0.015 --trunc-repair 12   # 窗口参数（此即默认值）
python scripts/run_full.py --mode lp --horizon 720                          # 导出 LP 文件
```

- solve / trunc 结果按 `output/exp/{mode}_{solver}_{horizon}h/{开跑时刻}/` 归档（log / 解 CSV / 平衡表 / meta.json / figures），重跑不覆盖；lp 模式写 output/ 根。
- trunc 支持 CLI 断点续算；大算例（horizon ≥ 4320，gurobi）自动 Threads=1 / Method=1 / NodefileStart=0.5。
- `--trunc-gap` 只作用于检修 MILP、窗口子模型、修复子模型；`--mip-gap` 只在 solve 模式生效；两模式的 LP 阶段均无 gap 概念。
- trunc 结束时报的 `gap_bound =（最终目标 − LP 下界）/ 最终目标` 是计算值，不是求解器设置。

```bash
# API 服务（接口格式见 API.md，冻结）：创建任务 / 查状态 / 取结果 / 检修计划
python run_server.py
# 例：POST /api/optimize  body 含 horizon、mode（annual/trunc）、trunc 参数
#     POST /api/maintenance/plan  火电年度检修计划（两阶段求解）

# 绘图：解 CSV + 原始 JSON → 22 张 png
python scripts/plot_results.py --csv <解.csv> --json examples/psopt_data_1030_已填充_标注版\(1\).json

# 试验矩阵：168/336/720 × annual/trunc × gurobi/copt 顺序跑并汇总
python scripts/run_benchmark.py

# 直连（不走 CLI）：src/run.py::run_optimization（dict 进 / 平衡表 dict 出）
python main.py
```

## 数据契约

数据以 JSONC（JSON with comments）组织，字段定义在 `src/data/contract.py`，校验规则在 `src/data/validator.py`。
模块级输入口径对照文档见 `doc/`（煤电、负荷、网络、电力平衡表等三方对照）。

## 求解流程

- **solve（五阶段）**：① LP 体检 → ② 滚动窗口 MILP 定启停框架 → ③ 固定启停全年 LP → ④ 热点时段局部重优化 → ⑤ 终检 + 物理校验 + 报表。
- **trunc（截断窗口）**：全周期 LP 下界 → 检修 MILP → 逐窗截断子模型（窗外变量按当前解代入）→ 固定整数全周期 LP → 缺电修复，对齐 MATLAB 快速版流程。
- **检修前置**：`maint_plan.py` 先解年度检修计划（目标年度+8 年等级工期），天数回填主算例 maintenance_day。
