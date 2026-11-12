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

## 求解参数与性能备忘

### 窗口 MILP 的两个停止条件（gap 与预算，先到先停）

trunc 模式的检修 MILP、窗口子模型、修复子模型每次求解同时设两个参数，**谁先满足谁触发停止**：

| 参数 | 含义 | 触发后的效果 |
|---|---|---|
| MIPGap（`--trunc-gap`） | 提前收工线：已证明窗口最优在 (1±gap) 内 | 拿到带 gap 保证的较优解 |
| 预算（WorkLimit / TimeLimit） | 工作量上限 | 停在当前 incumbent，gap 保障失效 |

要点：

- **设 gap=0.005 不等于每窗实际 gap ≤0.005**：预算先用完就以更大的实际 gap 收窗。窗口验收标准只有两条——解可行、整数变量取整，不看 gap（Python `trunc_strategy.py` 与 MATLAB quick 版同口径）。
- 预算单位两求解器不同：**Gurobi 的 WorkLimit 是"工作量"单位**（确定性指标，跨机器可复现）；**COPT 无等价参数，映射为 TimeLimit（墙钟秒）**，同数值直传——COPT 的同预算实际计算量随机器快慢漂移，结果可复现性弱。
- 窗口预算自适应放大：基础 120 × 子模型占全周期比例系数；无可行解时按 1/3/9 逐级加预算重试（这与 gap 无关，是兜底）。
- solve 模式的阶段 2 只设 MIPGap、不设预算，跑满 gap 为止。
- trunc 收尾报的 `gap_bound` 是事后计算值（对全周期 LP 下界），不代表任何求解器设置。

### 二值变量能少则少（同口径下直接省内存、提速）

分支定界只在 0-1 变量上分支，二进制个数直接决定搜索树规模与内存。本项目已落地的做法（8760 二进制 1,095,008 → 551,888）：

1. **指示变量声明连续**：启停指示 y_st/y_sd 由 Binary 改 Continuous——其可行域被 u（0-1）+ 最小启停/爬坡约束隐含，最优值不变，分支只在 u 上进行（MATLAB 同做法）。
2. **用连续累积量替代指示变量**：检修"累计开工次数"用连续变量差分递推；DR 响应删 y/z 二元省 70,080 个。
3. **凸成本分段线性化不设锁**：煤耗二次曲线 6 节点 5 段 δ 连续变量，凸性保证解自动落在折线上，无需 z/SOS2 开关变量。

### 约束构建避免逐项循环与稠密求和

- 表达式逐项 `+=` 链式求和复杂度 O(N²)（gurobipy / coptpy 实测），长表达式用 `quicksum` 或一次性构造。
- 滑窗累计类约束（如检修"一次连续 L 天"）写成**差分递推**（每行常数个非零元），不要每个时刻重新对窗内求和（每行 O(L) 个非零元）——检修约束族曾因稠密滑窗达 ~4000 万非零元、占全模型 78% 导致 8760 OOM，改差分后降到 ~1200 万。
- 新增约束族前先估算非零元量级（行数 × 每行非零元数），再定写法。

### 踩坑记录

| 问题 | 现象 | 修法 |
|---|---|---|
| Gurobi 大模型内存 | 自动并发 LP 双份内存，8760 OOM | horizon≥4320 自动 Threads=1 / Method=1 / NodefileStart=0.5 |
| MIQP 慢 | 目标含二次项（煤耗曲线） | 分段线性化清零二次项，MIQP→MILP |
| Windows 文件锁 | np.load 不关句柄，覆盖断点报 WinError 5 | 读写 .npz 用 with 块 |
| subprocess 中文乱码崩 | 读线程按 GBK 解码失败 | 显式 `encoding="utf-8"` |
| trunc 列序断言挂 | 企业循环内交错建组，求解器列序 ≠ _vars 迭代序 | 按矩阵列名查表对齐，勿按迭代序断言 |
| license 冲突 | Gurobi license 串行 | 不与 MATLAB 或另一求解进程并行 |
| 断点误用 | 改窗长/步长/预算/gap 后旧断点不匹配 | 断点签名含全部 trunc 参数，参数变即自动作废 |
