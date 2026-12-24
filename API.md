# API.md

- 启动：`python run_server.py`（默认 192.168.2.41:9995，`--host/--port` 可改）
- 功率单位万千瓦、电量单位万千瓦时，与后端 JSON 数据一致
- 长耗时求解走任务式：create 拿 task_id → 轮询 status → result 取两种模式的结果文件路径
- 所有接口响应统一经 make_response 包装；成功 200，参数/数据错 400（message 指明字段或原因），内部错误 500（堆栈只进服务日志）

## POST /api/psopt/task/create

创建求解任务，立即返回 task_id，求解在后台串行执行（同时多个任务排队）。请求体的 `path`、`huji_flag`、`channels`、`chain_overrides` 四项同 scps 的 `POST /api/scps/task/create`，另多一段 `params`。

一个任务固定把每省算两遍：先消纳（计划调度），后保供（充裕度评估）；结果文件每种模式一份。两种都算完才是 SUCCESS，耗时约是只算一遍的 2 倍。输入文件里 `system.static.mode` 写的值不看，由这里定。现在两种模式的求解逻辑相同，结果也相同。

`default_result/` 里已有这个输入的结果时不求解：服务读输入文件，取第一个对象的 `system.name`，在服务当前目录的 `default_result/` 里找 `<system.name>_result_消纳.json`、`<system.name>_result_保供.json`。两份都在，任务直接是 SUCCESS，result 返回这两个文件的路径；只有一份，任务是 FAILED，`error_message` 写明缺少哪一份；都没有，照常求解。`system.name` 相同的输入拿到同一份默认结果；这种情况不看 `params`。

请求体：

```json
{
  "path": "examples/hainan_kushui_2030_prediction_shortage_noplan_provinces.jsonc",
  "huji_flag": false,
  "channels": [],
  "chain_overrides": { "海南": [] },
  "params": {
    "horizon": 8760,
    "mode": "trunc",
    "solver": "gurobi",
    "trunc_win": 72,
    "trunc_step": 48,
    "trunc_lookahead": 72,
    "trunc_back": 24,
    "trunc_gap": 0.015,
    "trunc_repair": 12
  }
}
```

| 字段                   | 必填 | 说明                                                                                                                   |
| ---------------------- | ---- | ---------------------------------------------------------------------------------------------------------------------- |
| path                   | 是   | 多省输入文件在服务器上的路径（.json / .jsonc），内容是数组`[{省}, …]`；每个元素的结构见 `doc/输入数据data说明.md` |
| huji_flag              | 否   | 不传按 false。只管一件事：省间互济通道的一端是该省 `zones` 里没有的分区时，false 不报错、这条通道不建模，true 报错；psopt 不做省间互济 |
| channels               | 否   | 省间互济通道；psopt 不读，不传按空数组                                                                                 |
| chain_overrides        | 否   | 第一阶段执行链表`{省名: [行…]}`；psopt 不读                                                                         |
| params                 | 否   | psopt 求解参数，整段可省，各字段也可只传部分（scps 的请求体没有这一段）                                                |
| params.horizon         | 否   | 求解时域（小时），默认 8760                                                                                            |
| params.mode            | 否   | 求解模式`trunc` / `annual`，默认 trunc（两模式均支持 gurobi/copt/cplex/highs）；这是求解算法的开关，不是消纳 / 保供 |
| params.window_size     | 否   | 滚动窗口长度，默认 336（仅 mode=annual）                                                                               |
| params.step_size       | 否   | 滚动步长，默认 168（仅 mode=annual）                                                                                   |
| params.mip_gap         | 否   | MILP 相对容差，默认 0.05（仅 mode=annual）                                                                             |
| params.solver          | 否   | 求解器`gurobi` / `copt` / `cplex` / `highs`，默认 gurobi                                                       |
| params.trunc_win       | 否   | trunc 每窗整数决策小时数，默认 72（仅 mode=trunc）                                                                     |
| params.trunc_step      | 否   | trunc 每次确定的前段小时数，默认 48（仅 mode=trunc）                                                                   |
| params.trunc_lookahead | 否   | trunc 前瞻窗口小时数，默认 72（仅 mode=trunc）                                                                         |
| params.trunc_back      | 否   | trunc 回看窗口小时数，默认 24（仅 mode=trunc）                                                                         |
| params.trunc_gap       | 否   | trunc 窗口子模型 MIPGap，默认 0.015（仅 mode=trunc）                                                                   |
| params.trunc_repair    | 否   | trunc 切负荷局部修复半径（小时），默认 12（仅 mode=trunc）                                                             |

响应：

```json
{"success": true, "message": "任务已提交", "data": {"task_id": "cb488266e845"}, "timestamp": "2026-11-09T11:27:25.104557"}
```

缺必填字段 → 400：

```json
{"success": false, "message": "请求参数错误: body.path: Field required", "data": null, "timestamp": "2026-12-18T10:43:21.483649"}
```

（只带旧的 `data` 也是按缺 `path` 报。）

注意：读文件和数据校验在后台任务内执行（文件不存在、内容不是数组、校验不过），create 的响应里看不出，看 status 的 `FAILED`。

## POST /api/psopt/task/status

查询任务状态，只返回状态四字段，不含结果。

请求体：

```json
{"task_id": "cb488266e845"}
```

响应（求解中，正在算消纳；算保供时 `detailed_status` 是 `求解中（保供）`）：

```json
{"success": true, "message": "ok", "data": {"status": "RUNNING", "progress": 50, "detailed_status": "求解中（消纳）", "error_message": null}, "timestamp": "2026-11-09T11:27:27.104557"}
```

响应（失败，error_message 为后台数据校验或求解错误原因）：

```json
{"success": true, "message": "ok", "data": {"status": "FAILED", "progress": 50, "detailed_status": "失败", "error_message": "[海南] 水电 ... 长度须为 12（月度）或 8760（小时）"}, "timestamp": "2026-11-09T11:27:27.104557"}
```

| 字段            | 值                                                                   |
| --------------- | -------------------------------------------------------------------- |
| status          | `PENDING`（排队）/ `RUNNING`（求解中）/ `SUCCESS` / `FAILED` |
| progress        | 0 排队、50 求解中、100 完成（粗粒度，不报阶段进度）                  |
| detailed_status | 排队中 / 求解中 / 求解中（消纳）/ 求解中（保供）/ 完成 / 失败                   |
| error_message   | FAILED 时给原因，其余 null；消纳或保供算到一半出错时，原因前面带「消纳：」或「保供：」 |

任务不存在 → 400：

```json
{"success": false, "message": "任务 nope 不存在", "data": null, "timestamp": "2026-11-09T11:28:05.396023"}
```

求解日志在服务端 `output/solve_{task_id}.log`，消纳、保供两种模式共用这一个文件。

## GET /api/psopt/task/list

全部任务的状态概览，按创建顺序，不含结果；字段同 status。

请求：无参数。

响应（示例两个任务）：

```json
{"success": true, "message": "ok", "data": [{"task_id": "cb488266e845", "status": "SUCCESS", "progress": 100, "detailed_status": "完成", "error_message": null}, {"task_id": "a1b2c3d4e5f6", "status": "RUNNING", "progress": 50, "detailed_status": "求解中", "error_message": null}], "timestamp": "2026-11-09T11:27:27.104557"}
```

无任务时 `data` 为 `[]`。

## POST /api/psopt/task/result

取任务结果：返回两种模式的结果文件路径 `{"消纳": 路径, "保供": 路径}`（2026-12-23 改，原来一个 `path`，见 DECISIONS 同日条）。路径是绝对路径、分隔符用 `/`（请求里传相对路径时按服务器的当前目录补全）。结果文件在输入文件旁：`<输入文件名>_result_消纳.json`、`<输入文件名>_result_保供.json`，每种模式各算完就写好，一行、不带空格。仅 SUCCESS 可取，否则 400（同上格式，message 为"任务 xx 未完成，当前状态 RUNNING"）；保供算到一半失败时，消纳那份文件已经在磁盘上，但接口不给路径。

请求体：

```json
{"task_id": "cb488266e845"}
```

响应：

```json
{
  "success": true,
  "message": "ok",
  "data": {
    "消纳": "C:/demo/psopt/examples/hainan_kushui_2030_prediction_shortage_noplan_provinces_result_消纳.json",
    "保供": "C:/demo/psopt/examples/hainan_kushui_2030_prediction_shortage_noplan_provinces_result_保供.json"
  },
  "timestamp": "2026-11-09T11:27:31.104557"
}
```

### 结果文件内容

两种模式各一份文件，结构相同；现在求解逻辑还没分模式，两份的内容也相同。
最外层 `{省名: 结果}`，省名取各省分区的 `province_id`。每省五项，先后固定：

| 项             | 内容                                         |
| -------------- | -------------------------------------------- |
| balance        | 电力平衡表`{"headers": 列名, "rows": 行}`  |
| overhaul       | 煤电检修计划，行列表                         |
| storage        | 储能逐台逐时表，每台一项                     |
| thermal        | 火电逐台逐时表`{uid: {"headers", "rows"}}` |
| control_moment | 控制时刻表                                   |

balance：每小时一行，共 horizon 行；首列 hour 是时刻字符串 `"月/日 时"`，其余是数值（功率万kW），保留 3 位小数。

balance.headers 列序：

> hour、核电、煤电最小技术出力、生物质最小技术出力、气电最小技术出力、水电强迫、煤电可调、生物质可调、气电可调、启停调峰气电、新能源友好电站、光热、水电可调、风电、光伏、电力不足、压缩空气储能、抽水蓄能、氢储能、电化学储能、发电曲线、修正后负荷曲线、需求响应、送电曲线、本地负荷、热备用需求、热备用、冷备用、电力盈亏、弃风、弃光、弃水、新能源友好电站弃电、净负荷

（34 列，列名、列序同 scps；唯一定义处 `src/solution/reporter.py::BALANCE_HEADERS`，各列算式见 `doc/电力平衡表字段对照.md`）
overhaul（煤电检修计划，列集同 scps overhaul_plan.csv；按煤电数据序每台每个**完整工期**检修段一行——段长 = ceil(24×maintenance_day)，短算例中被窗末截断的段不返回；无检修输出 `[]`）：

| 字段                                                                                                                                                                                                                                 | 说明                                              |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------- |
| uid                                                                                                                                                                                                                                  | 煤电机组 uid                                      |
| p_nom_wan_kw                                                                                                                                                                                                                         | 装机容量（万千瓦）                                |
| start_week / end_week                                                                                                                                                                                                                | 起止周号 = 起止小时 // 168                        |
| start_hour / end_hour                                                                                                                                                                                                                | 检修起止小时下标（end_hour 含端）                 |
| days                                                                                                                                                                                                                                 | 工期天数 = (end_hour + 1 − start_hour) / 24      |
| source                                                                                                                                                                                                                               | 恒`optimized`（psopt 煤电检修时点全为内部决策） |
| thermal：每台`{"headers": [hour, 出力, 开机标记], "rows": [[hour, 出力, 开机标记], …]}`，每小时一行；hour 是从 0 起的小时序号，出力 万kW 保留 3 位小数，开机标记 0 停机、1 开机。键的先后是煤电、气电、生物质，各类里同输入顺序。 |                                                   |

storage：每台 `{"uid", "headers", "rows", "energy_wan_kwh", "energy_min_wan_kwh", "energy_max_wan_kwh"}`；`headers` 是 `[hour, 充电功率, 放电功率, 期初储量, 期末储量, 期末SOC]`，rows 每小时一行，功率 万kW、储量 万kWh 保留 3 位小数；三项容量是 万kWh，不取整。先后是电化学、压缩空气、抽水蓄能、氢。scps 这张表另有 14 列扫描中间量，psopt 不出。

control_moment：控制时刻是电力盈亏最小的小时（并列时依次比缺电、热备缺口 + 冷备缺口、本地负荷、储能放电，仍并列取最早的）。12 个键的数值都不取整：

| 键                 | 说明                                                                                                                                                       |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 控制时刻           | 写法同平衡表首列                                                                                                                                           |
| 全社会最大负荷     | 全时域本地负荷的最大值                                                                                                                                     |
| 控制时刻负荷       | 控制时刻的本地负荷                                                                                                                                         |
| 负荷率             | 控制时刻负荷 ÷ 全社会最大负荷                                                                                                                             |
| 用户侧调节能力     | 各需求响应企业最大潜力之和                                                                                                                                 |
| 电力供应充裕度     | （有效顶峰能力 + 用户侧调节能力）÷ 控制时刻负荷；有效顶峰能力是各类电源扣检修、受阻后能发的出力，算法见`src/solution/reporter.py::build_control_moment` |
| 电力盈亏           | 控制时刻的电力盈亏 = 热备盈余 + 冷备盈余 − 热备缺口 − 冷备缺口 − 缺电                                                                                   |
| 缺电               | 控制时刻的电力不足，正数                                                                                                                                   |
| 热备缺口、冷备缺口 | max(需求 − 备用, 0)                                                                                                                                       |
| 热备盈余、冷备盈余 | max(备用 − 需求, 0)                                                                                                                                       |

scps 结果里每省的 order、summary、mutual_aid 和顶层「省间互济」，psopt 不出。

## POST /api/maintenance/plan

年度检修规划（检修前置模型），**同步接口**：模型秒级出解，不走任务表，直接返回规划结果；数据校验错在本响应即 400（与主求解任务"校验在后台看 status"不同）。输出经后端回填主数据 JSON 煤电段 `maintenance_day` 后再调主求解接口。

请求体：

```json
{
  "data": {
    "global": {
      "start_year": 2026,
      "target_year_index": 1,
      "n_years": 8,
      "time_limit_s": 1800.0,
      "mip_gap": 0.0001
    },
    "units": [
      { "name": "海口电厂新厂_#1", "capacity_wan_kw": 33.0, "participate": true, "fixed_cycle": null }
    ],
    "duration_table": [
      { "cap_lo_wan_kw": 10, "cap_hi_wan_kw": 20, "level_a_days_lo": 32, "level_a_days_hi": 38,
        "level_c_days_lo": 9, "level_c_days_hi": 12 }
    ]
  },
  "params": { "solver": "gurobi" }
}
```

输入字段（结构同 `examples/maint_plan_input.json`，12 台机组全量略）：

| 字段                | 必填 | 说明                                                                                                                                                                 |
| ------------------- | ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| data.global         | 是   | 五键全必填：start_year（起始自然年）、target_year_index（取第几年规划，1~8）、n_years（固定 8，两个 A-C-C-C 循环）、time_limit_s（求解时限秒，正）、mip_gap（[0,1)） |
| data.units          | 是   | 机组列表，至少一台 participate=true；每台四键：name、capacity_wan_kw（万千瓦）、participate（bool）、fixed_cycle（null=优化定，1~4=指定第 k 年 A 级）                |
| data.duration_table | 是   | 工期插值表，容量档左闭右开、升序不重叠；六键：cap_lo_wan_kw、cap_hi_wan_kw、level_a_days_lo/hi、level_c_days_lo/hi（天）；容量落在区间外取边界值                     |
| params              | 否   | 整段可省                                                                                                                                                             |
| params.solver       | 否   | 求解器`gurobi` / `copt` / `cplex` / `highs`，默认 gurobi                                                                                                     |

响应（units 12 台节选；plan/workload 数组下标 y-1 对应第 y 年）：

```json
{
  "success": true,
  "message": "ok",
  "data": {
    "target_year": 2026,
    "units": [
      { "name": "海口电厂新厂_#1", "capacity_wan_kw": 33.0, "level": "C", "days": 19 },
      { "name": "西南电厂_#1", "capacity_wan_kw": 35.0, "level": "A", "days": 52 }
    ],
    "plan": [
      { "name": "海口电厂新厂_#1", "levels": ["C", "A", "C", "C", "C", "A", "C", "C"], "days": [19, 52, 19, 19, 19, 52, 19, 19] }
    ],
    "workload": [
      { "year": 2026, "q_wan_kw_day": 8253.0, "dev_wan_kw_day": 43.5, "n_level_a": 3 }
    ],
    "mean_wan_kw_day": 8296.5,
    "total_dev_wan_kw_day": 348.0
  },
  "timestamp": "2026-11-10T16:00:00.000000"
}
```

| 输出字段                               | 说明                                                              |
| -------------------------------------- | ----------------------------------------------------------------- |
| target_year                            | 目标年度自然年（start_year + target_year_index − 1）             |
| units                                  | 目标年度各机组检修等级（A 大修 / C 小修）与工期天数               |
| plan                                   | 每台 8 年等级与工期（levels、days 等长 8）                        |
| workload                               | 逐年容量加权检修工作量 q（万千瓦·天）、对 8 年均值偏差、A 级台数 |
| mean_wan_kw_day / total_dev_wan_kw_day | 8 年均值工作量 / 总绝对偏差（模型目标）                           |

缺键/越界 → 400（message 指明位置，如 `global 缺键: target_year_index`、`units[3]（金海自备发电厂_#4）缺键: capacity_wan_kw`）。

与主求解共用串行锁：若后台正在跑全年求解，本请求排队等待（不拒绝）。

## 限制

- 任务存内存：服务重启后 task_id 失效，须重新 create
- 一次只跑一个求解，其余排队（求解器 license 与内存所限）
