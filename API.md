# API.md

- 启动：`python run_server.py`（默认 192.168.2.41:9995，`--host/--port` 可改）
- 功率单位万千瓦、电量单位万千瓦时，与后端 JSON 数据一致
- 长耗时求解走任务式：create 拿 task_id → 轮询 status → result 取表
- 所有接口响应统一经 make_response 包装；成功 200，参数/数据错 400（message 指明字段或原因），内部错误 500（堆栈只进服务日志）

## POST /api/psopt/task/create

创建求解任务，立即返回 task_id，求解在后台串行执行（同时多个任务排队）。

请求体：

```json
{
  "data": { "system": "...", "zones": "..." },
  "params": {
    "horizon": 8760,
    "mode": "annual",
    "window_size": 336,
    "step_size": 168,
    "mip_gap": 0.05,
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

| 字段                   | 必填 | 说明                                                                                   |
| ---------------------- | ---- | -------------------------------------------------------------------------------------- |
| data                   | 是   | 后端全量数据（psopt JSON 解析结果，结构与 examples 数据同构）详细见输入数据data说明.md |
| params                 | 否   | 整段可省，各字段也可只传部分                                                           |
| params.horizon         | 否   | 求解时域（小时），默认 8760                                                            |
| params.mode            | 否   | 求解模式`annual` / `trunc`，默认 annual（两模式均支持 gurobi/copt 后端）           |
| params.window_size     | 否   | 滚动窗口长度，默认 336（仅 mode=annual）                                               |
| params.step_size       | 否   | 滚动步长，默认 168（仅 mode=annual）                                                   |
| params.mip_gap         | 否   | MILP 相对容差，默认 0.05（仅 mode=annual）                                             |
| params.solver          | 否   | 求解器`gurobi` / `copt` / `cplex` / `highs`，默认 gurobi                       |
| params.trunc_win       | 否   | trunc 每窗整数决策小时数，默认 72（仅 mode=trunc）                                     |
| params.trunc_step      | 否   | trunc 每次确定的前段小时数，默认 48（仅 mode=trunc）                                   |
| params.trunc_lookahead | 否   | trunc 前瞻窗口小时数，默认 72（仅 mode=trunc）                                         |
| params.trunc_back      | 否   | trunc 回看窗口小时数，默认 24（仅 mode=trunc）                                         |
| params.trunc_gap       | 否   | trunc 窗口子模型 MIPGap，默认 0.015（仅 mode=trunc）                                   |
| params.trunc_repair    | 否   | trunc 切负荷局部修复半径（小时），默认 12（仅 mode=trunc）                             |

响应：

```json
{"success": true, "message": "任务已提交", "data": {"task_id": "cb488266e845"}, "timestamp": "2026-11-09T11:27:25.104557"}
```

缺必填字段（如 data）→ 400：

```json
{"success": false, "message": "请求参数错误: body.data: Field required", "data": null, "timestamp": "2026-11-09T11:30:41.108916"}
```

注意：数据校验在后台任务内执行，校验失败不体现在 create 响应，看 status 的 `FAILED`。

## POST /api/psopt/task/status

查询任务状态，只返回状态四字段，不含结果。

请求体：

```json
{"task_id": "cb488266e845"}
```

响应（求解中）：

```json
{"success": true, "message": "ok", "data": {"status": "RUNNING", "progress": 50, "detailed_status": "求解中", "error_message": null}, "timestamp": "2026-11-09T11:27:27.104557"}
```

响应（失败，error_message 为后台数据校验或求解错误原因）：

```json
{"success": true, "message": "ok", "data": {"status": "FAILED", "progress": 50, "detailed_status": "失败", "error_message": "[海南] 水电 ... 长度须为 12（月度）或 8760（小时）"}, "timestamp": "2026-11-09T11:27:27.104557"}
```

| 字段            | 值                                                                   |
| --------------- | -------------------------------------------------------------------- |
| status          | `PENDING`（排队）/ `RUNNING`（求解中）/ `SUCCESS` / `FAILED` |
| progress        | 0 排队、50 求解中、100 完成（粗粒度，不报阶段进度）                  |
| detailed_status | 排队中 / 求解中 / 完成 / 失败                                        |
| error_message   | FAILED 时给原因，其余 null                                           |

任务不存在 → 400：

```json
{"success": false, "message": "任务 nope 不存在", "data": null, "timestamp": "2026-11-09T11:28:05.396023"}
```

求解日志在服务端 `output/solve_{task_id}.log`。

## GET /api/psopt/task/list

全部任务的状态概览，按创建顺序，不含结果；字段同 status。

请求：无参数。

响应（示例两个任务）：

```json
{"success": true, "message": "ok", "data": [{"task_id": "cb488266e845", "status": "SUCCESS", "progress": 100, "detailed_status": "完成", "error_message": null}, {"task_id": "a1b2c3d4e5f6", "status": "RUNNING", "progress": 50, "detailed_status": "求解中", "error_message": null}], "timestamp": "2026-11-09T11:27:27.104557"}
```

无任务时 `data` 为 `[]`。

## POST /api/psopt/task/result

取任务结果（电力平衡表 + 煤电检修计划）。`data` 外层结构与 scps `POST /api/scps/solve` 同构（2026-11-24 改，原 headers/rows 直接放 `data` 下，见 DECISIONS 同日条）。仅 SUCCESS 可取，否则 400（同上格式，message 为"任务 xx 未完成，当前状态 RUNNING"）。

请求体：

```json
{"task_id": "cb488266e845"}
```

响应（rows 节选，实际 horizon 行；首列日期字符串 `"月/日 时"`，其余数值不四舍五入）：

```json
{
  "success": true,
  "message": "ok",
  "data": {
    "balance": {
      "headers": ["日期", "核电", "煤电最小技术出力", "……共 33 列"],
      "rows": [
        ["1/1 0", 382.5, 14.85, "……"],
        ["1/1 1", 382.5, 14.85, "……"]
      ]
    },
    "overhaul": [
      {"uid": "海口电厂新厂_#2", "p_nom_wan_kw": 33, "start_week": 1, "end_week": 2,
       "start_hour": 186, "end_hour": 401, "days": 9, "source": "optimized"}
    ]
  },
  "timestamp": "2026-11-09T11:27:31.104557"
}
```

balance.headers 列序：

> 日期、核电、煤电最小技术出力、生物质最小技术出力、气电最小技术出力、水电强迫、煤电可调、生物质可调、气电可调、启停调峰气电、新能源友好电站、光热、水电可调、风电、光伏、电力不足、压缩空气储能、抽水蓄能、氢储能、电化学储能、发电曲线、修正后负荷曲线、需求响应、送电曲线、本地负荷、热备用、旋转备用、旋备缺口、停备缺口、电力盈亏、弃风、弃光、弃水

（33 列，唯一定义处 `src/solution/reporter.py::BALANCE_HEADERS`）

overhaul（煤电检修计划，列集同 scps overhaul_plan.csv；按煤电数据序每台每个**完整工期**检修段一行——段长 = ceil(24×maintenance_day)，短算例中被窗末截断的段不返回；无检修输出 `[]`）：

| 字段                  | 说明                                              |
| --------------------- | ------------------------------------------------- |
| uid                   | 煤电机组 uid                                      |
| p_nom_wan_kw          | 装机容量（万千瓦）                                |
| start_week / end_week | 起止周号 = 起止小时 // 168                        |
| start_hour / end_hour | 检修起止小时下标（end_hour 含端）                 |
| days                  | 工期天数 = (end_hour + 1 − start_hour) / 24      |
| source                | 恒`optimized`（psopt 煤电检修时点全为内部决策） |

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
