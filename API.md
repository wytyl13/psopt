# API.md

- 启动：`python run_server.py`（默认 192.168.10.165:9995，`--host/--port` 可改）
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
    "window_size": 336,
    "step_size": 168,
    "mip_gap": 0.05,
    "solver": "gurobi"
  }
}
```

| 字段               | 必填 | 说明                                                          |
| ------------------ | ---- | ------------------------------------------------------------- |
| data               | 是   | 后端全量数据（psopt JSON 解析结果，结构与 examples 数据同构） |
| params             | 否   | 整段可省，各字段也可只传部分                                  |
| params.horizon     | 否   | 求解时域（小时），默认 8760                                   |
| params.window_size | 否   | 滚动窗口长度，默认 336                                        |
| params.step_size   | 否   | 滚动步长，默认 168                                            |
| params.mip_gap     | 否   | MILP 相对容差，默认 0.05                                      |
| params.solver      | 否   | 求解器`gurobi` / `copt`，默认 gurobi                      |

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

取任务结果（电力平衡表）。仅 SUCCESS 可取，否则 400（同上格式，message 为"任务 xx 未完成，当前状态 RUNNING"）。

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
    "headers": ["日期", "核电", "煤电最小技术出力", "……共 28 列"],
    "rows": [
      ["1/1 0", 382.5, 14.85, "……"],
      ["1/1 1", 382.5, 14.85, "……"]
    ]
  },
  "timestamp": "2026-11-09T11:27:31.104557"
}
```

headers 列序：

> 日期、核电、煤电最小技术出力、生物质最小技术出力、气电最小技术出力、水电强迫、煤电可调、生物质可调、气电可调、启停调峰气电、一体化（风光储，无抽水）、水电可调、风电、光伏、光热、电力不足、抽水蓄能、新型储能（电池+氢+压空）、发电曲线、修正后负荷曲线、需求响应、送电曲线、本地负荷、水火备用（含电池抽蓄）、旋转备用、旋备缺口、停备缺口、电力盈亏

## 限制

- 任务存内存：服务重启后 task_id 失效，须重新 create
- 一次只跑一个求解，其余排队（求解器 license 与内存所限）
