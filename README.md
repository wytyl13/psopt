# psopt: 电力系统生产模拟优化工具

## 项目简介

`psopt` 是基于 Python 3.10 的电力系统时序生产模拟优化框架，与 MATLAB 版模型（协作者）双实现对照维护。
覆盖煤、气、核、水、风、光、光热、一体化、生物质、电池、抽蓄、氢、CAES、需求响应、备用、碳排放约束，共 11 个电源/系统模块；含火电年度检修前置模型与 22 张结果图集。
两种求解模式应对 8760 小时全量 MILP：五阶段滚动（solve）与截断窗口（trunc）。已实现 gurobi / copt / cplex / highs（HiGHS，开源）四个求解器适配器。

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
│   ├── solver/                      # 求解器适配（gurobi / copt / cplex / highs）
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
conda create -n psopt python=3.10 -y
conda activate psopt
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
# 将 cplex10.zip 解压到 C:\Users\<用户名>\.conda\envs\psopt\Lib\site-packages\cplex（最终结构 ...site-packages\cplex\__init__.py，外层不要多套目录）
python -c "import cplex; print(cplex.__version__)"   # 验证，打印 22.1.0.0 即装好
```

Gurobi 需单独配置许可证；license 串行（不可与 MATLAB 同时求解）。

```PowerShell
$env:GRB_LICENSE_FILE = "C:\gurobi1300\win64\bin\gurobi.lic"
```

```CMD
set GRB_LICENSE_FILE=C:\gurobi1103\gurobi.lic
```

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
python run_server.py --host 0.0.0.0 --port 9995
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

输入数据以 JSONC（JSON with comments，带 `//` 注释，注释里写单位与口径说明）组织：

- **主算例** `examples/psopt_data_1030_已填充_标注版(1).json`，顶层三段：
  - `system`：年份、步长（timestep_h）、时段数（periods）、静态参数表（static）、逐时台账（timeseries，如供暖标记 is_heating_t）；
  - `zones[]`：每个分区含 zone_id、负荷 `load`，以及煤 / 气 / 核 / 水 / 风 / 光 / 光热 / 一体化 / 生物质 / 电池 / 抽蓄 / 氢 / 压空 / 需求响应 / 备用需求（reserve_requirement）各设备段，每台机组分 `static`（参数）与 `timeseries`（全年曲线）；
  - `inter_zonal`：省内断面线路（lines）、省间互济通道（inter_provincial_channels，空表不激活）、既定跨省送受电计划（inter_provincial_schedule，正=受入）。
- 时序台账均为 8760 小时全年序列，加载时按 periods 截窗；水电月度电量台账自动展开为逐时。
- **检修前置模型输入** `examples/maint_plan_input.json`（机组容量与允许检修窗口，机组名与主算例煤电 uid 一致）。
- 校验规则在 `src/data/validator.py`（缺列 / 缺值 / 长度不符即报错）；各模块字段与 Word / MATLAB 的三方对照文档见 `doc/`（煤电、负荷、网络、电力平衡表等）。

## 求解流程

- **solve（五阶段）**：① LP 体检 → ② 滚动窗口 MILP 定启停框架 → ③ 固定启停全年 LP → ④ 热点时段局部重优化 → ⑤ 终检 + 物理校验 + 报表。
- **trunc（截断窗口）**：全周期 LP 下界 → 检修 MILP → 逐窗截断子模型（窗外变量按当前解代入）→ 固定整数全周期 LP → 缺电修复，对齐 MATLAB 快速版流程。

![solve 与 trunc 的滚动窗口推进（各示前 3 窗）](examples/求解模式窗口示意.png)

- **检修前置**：`maint_plan.py` 先解年度检修计划（目标年度+8 年等级工期），天数回填主算例 maintenance_day。

## 求解参数与性能备忘

### 窗口求解的两个停止条件：gap 和预算，谁先到谁停

每窗求解同时设两个参数：

- **MIPGap**（`--trunc-gap`）：收工线，到了就收，拿到带保证的较优解。
- **预算**（WorkLimit / TimeLimit）：兜底线，先用完就停在当前解，**实际 gap 可能比设的大**。窗口验收只看解可行、整数取整，不看 gap（与 MATLAB 同口径）。

真实一例（Python trunc 168h，gap 设 0.015）：窗口 1 预算先用完，gap 停在 0.01514 就收窗了；窗口 2/3 是 gap 先到：

```text
[trunc] 检修安排已定（0 台开工，状态 OPTIMAL）。
[trunc] 窗口基础预算 120.0（Gurobi=work/COPT=秒，全周期回退 120.0）。
[trunc] 窗口 0-71h 第 1 次接受：91303 行×60591 列，310.3s，gap=0.015136446937248974。
[trunc] 窗口 48-119h 第 1 次接受：91327 行×60610 列，19.9s，gap=0.014992037845226416。
[trunc] 窗口 96-167h 第 1 次接受：61087 行×40450 列，82.8s，gap=0.013514434339162783。
```

预算单位两边不一样：**Gurobi 的 WorkLimit 是工作量**（跨机器可复现）；**COPT 没这个参数，只能换成 TimeLimit 墙钟秒**——同一数值在快慢机器上实际干的活不一样（下面实测表 COPT 成本差 18.7% 就是这么来的）。

其余：窗口预算 = 基础 120 × 子模型占全周期比例；无可行解按 1/3/9 三级加预算重试；solve 模式阶段 2 只设 gap 不设预算；trunc 收尾报的 gap_bound 是事后算的，不是求解器设置。

### 二值变量能少则少

分支定界只在 0-1 变量上分支，二进制越少树越小、内存越省。已落地的省法（8760 二进制 109.5 万 → 55.2 万）：

1. 启停指示 y_st/y_sd 声明成连续：u 的约束已经把它卡死，最优值不变，分支只在 u 上做（MATLAB 同做法）。
2. 用连续累积变量顶替指示变量：检修累计开工次数差分递推；DR 删 y/z 二元省 7 万个。
3. 凸成本折线不设锁：煤耗折线只用 δ 连续变量，凸性自动把解压在折线上，不用 z/SOS2 开关。

### 长约束别逐项循环累加

- 逐项 `+=` 是 O(N²)（gurobipy / coptpy 实测），长表达式用 `quicksum`。
- 滑窗累计类约束写成差分递推（每行常数个非零元），别每个时刻把窗内重新求一遍和——检修约束族曾因此堆到 ~4000 万非零元、占全模型 78%，8760 直接 OOM，改差分后 ~1200 万。
- 新加约束族前先估量级：行数 × 每行非零元数。

### 自建建模层 vs 通用建模框架

**自建的好处**

- **可控**：变量命名、结构、写法全在自己手里——trunc 按列名对齐解、LP 逐系数核对、凸折线不加锁变量。
- **求解器接口随便改**：WorkLimit 映射 TimeLimit、写 LP、断点签名含全部参数这类私货需求，框架没有的想加就加。
- **依赖轻、好排查**：装个 gurobipy / coptpy 就能跑，交付部署不拖框架全家桶；出问题栈就在自己几百行代码里。
- 构建速度和 Pyomo 一个水平（微基准实测），性能不是选它的理由。

**自建的劣势**

- **全得自己写、错了没兜底**：折线节点、凸性断言、边界处理全手搓，公式一复杂容易把任务搞复杂、写错；框架一行 addGenConstrPWL 就出结果，代价只是塞进一堆辅助 0-1 / SOS2 变量把模型撑大。
- **维护靠人**：框架有社区修 bug、发新版、官方文档；自建的文档就是自己写的注释，人一变动就成祖传代码。
- **功能要现造**：indicator 约束、lazy constraint、回调、灵敏度分析这些框架现成件，自建得一个一个补。
- **坑要自己踩**：框架被全球用户踩过一遍；自建的边角 bug（Windows 文件锁、列序分岔这类）只有自己撞上才知道。

**什么时候该考虑换通用框架**

- 团队要扩张或交接，新人只会 Pyomo，没人想学自家的 core；
- 要用框架现成的高级特性（indicator、lazy constraint、广义约束、灵敏度分析）；
- 一次性 / 探索性原型，验证完就扔，不值得养一套 core；
- 求解器经常换，框架天然多后端；
- 自建层开始频繁打补丁、修 core 的时间超过建模本身——该换了。

本项目仍用自建的理由：与 MATLAB 双实现**逐系数对照**是核心工作方式，可控性权重最高；维护风险用「core / solver 只由一人改」的分工规则顶着。

### 实测效率（trunc，gap 0.015，窗 72 / 步 48 / 前瞻 72 / 回看 24，海南 2030 算例）

| 端              | 周期  | 耗时  | 总成本（万元） | 对 LP 下界 | 参数量（约束 / 变量 / 整数） |
| --------------- | ----- | ----- | -------------- | ---------- | ---------------------------- |
| MATLAB + Gurobi | 168h  | 340 s | 24073.78       | 3.092%     | 208,675 / 85,372 / 12,104    |
| Python + Gurobi | 168h  | 381 s | 24105.63       | 3.220%     | 105,991 / 70,698 / 12,272    |
| Python + COPT   | 168h  | 483 s | 28678.96       | 18.65%     | 同上                         |
| MATLAB + Gurobi | 8760h | 2.5 h | —             | —         | —                           |
| Python + Gurobi | 8760h | 4 h   | —             | —         | —                           |

- 耗时口径：MATLAB 340 s 是求解段（另建模读数 ~47 s）；Python 是全程，其中求解器时间 Gurobi ≈32 s、COPT ≈110 s，大头在逐窗建模取数（分阶段数见各 run 的 meta.json）。
- 8760 成本与参数量暂未统计，留空待补。
- 168h 三侧原始输出存档（解 / 日志 / 平衡表 / 图）在 `doc/`：MATLAB 侧 `matlab_168h_gap0015(1).zip`、Python Gurobi 侧 `gurobi_python_168_0.015_trunk.zip`、Python COPT 侧 `trunc_copt_168h_0.015.zip`。

### 实测效率（annual，gap 0.015，五阶段策略 窗 336 / 步 168，海南 2030 算例）

| 端              | 周期 | 耗时   | 总成本（万元） | 对 LP 下界 | 参数量（约束 / 变量 / 整数） |
| --------------- | ---- | ------ | -------------- | ---------- | ---------------------------- |
| Python + Gurobi | 168h | 769 s  | 24403.56       | 2.55%      | 101,449 / 68,344 / 11,264    |
| Python + Gurobi | 336h | 1919 s | 47663.12       | 2.71%      | 202,781 / 136,580 / 22,520   |
| Python + Gurobi | 720h | 3088 s | 104393.06      | 3.81%      | 434,397 / 292,548 / 48,248   |

- 耗时为全程（meta.json total_time），大头在阶段 2 滚动 MILP（168 / 336 / 720h 分别 735 / 1881 / 3025 s；阶段 1 全年 LP 体检 9 / 13 / 24 s）。
- 对 LP 下界 =（总成本 − 阶段 1 全年 LP）/ 阶段 1 LP，三周期 LP 分别 23797.06 / 46405.67 / 100558.46。
- 三次运行在抽蓄拆 3 台（2026-11-12 午后）之前，参数量与成本跟拆分后的 run 不可直接对比；存档在 `output/exp/annual_gurobi_{168,336,720}h/`（时间戳 20261112_120806 / 122204 / 125510）。

### 问题解答：

- **光伏等一些电源为什么都在早上8点出力**：8 点夹在夜间的风过剩谷和上午 10 点起的光伏洪水之间，属于每天的净负荷尖峰，是唯一「多发 1 度能顶真燃料」的小时。所以储热罐、小水电日水量、抽蓄全在这个小时套利
- **抽蓄和新型储能为什么同时刻充放电不同步**？系统每小时要备够 108.8 万kW 备用，缺了按 8 万元罚，基本必达。备用只算在线机组：中午新能源大发、净负荷低，大部分火电停机，在线台数太少，能腾的备用不够。这时轮到储能顶上，但各类储能出备用的条件不同：抽蓄开机空转就行，电池不充电就行，压空和氢必须放电、还各有最低出力（3.0 / 0.4）——于是压空放着电值班，抽蓄同时抽水囤能量，看起来像「一边放一边充」。加上各储能峰谷套利的节奏本来就不同，状态不同步是正常的，模型没问题。

## 重点开发记录

> 详细过程见 PLAN.md「当前状态」与 DECISIONS.md，逐周汇报见 任务分工.md。

- 11-03：core 变量操作收敛到 Model 层、二进制自动登记、u_solution 矩阵化；接入真实后端数据（水电月度展开、检修计划生成等）。
- 11-05 ~ 07：coal / load / network 三方对照逐模块收工；煤电检修改模型内决策；合入协作者第一批；11 模块 check_one 全绿。
- 11-09：服务化（run_optimization + FastAPI，API.md）；煤耗曲线分段线性化 MIQP→MILP；修碳帽煤电取键错。
- 11-10：备用改软约束惩罚式；gas 收工；检修前置模型 + API；合入协作者第二批（乙六模块 + 省级周备用）。
- 11-11：与杨晓春老师核对求解策略与煤 / 气 / 负荷 / 平衡 / 系统五模块（MATLAB 三阶段 8760h 约 1h、五阶段 8760h 无解；Python 五阶段 760h 6 min）；trunc 截断窗口模式对齐 MATLAB 快速版（CLI + API）；绘图 22 图；8760 OOM 定案（检修滑窗稠密→差分递推）；六份 LP 双侧比对；同步方案 6 处。
- 11-12：y_st/y_sd 连续化（二进制 109.5 万→55.2 万）；试验矩阵脚本；输入核查 7 项（抽蓄拆 3 台等）；绘图对齐 168h 图集 + 补成本三图；修 gas / 友好站 FOM 两处；备用周峰完整自然周口径；平衡表 28→33 列；README 重写。
- 11-13：MATLAB 168h gap0.015 实验归档（output/matlab_168h_gap0015）；README 数据契约改输入 JSON 描述。
- 11-16：COPT 求解期间 API 全接口阻塞——定因留白：coptpy `solve()` 全程持 GIL 锁死 uvicorn 事件循环（实验证实：同题 20s 求解主线程心跳全程冻结；gurobipy / cplex 释放 GIL 无此问题），无求解器参数可解；先不改；
- 11-16：cplex 适配器落地，24h 零容差 A/B 与 gurobi 终值逐位一致；
- 11-16：HiGHS 开源适配器落地，三求解器零容差终值逐位一致（MILP 比 gurobi 慢 3 倍，大算例仍用商用）；
- 11-16：API solver 参数放开 cplex/highs，HTTP 端到端 highs 验证通过；
- 待办：数据层面新增省内分区、省外分区；代码层面兼容省内分区、省外分区；
