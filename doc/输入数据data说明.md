# 输入数据 data 说明（psopt / scps 共用）

> 2026-11-24 首建。只写两项目的共用关系与四种模式的差异；字段级格式见 README「数据契约」和 `doc/` 各模块对照文档，本文不重复。

## 1. 两个项目用同一份 data

- psopt 请求 `{data, params}`，scps 请求 `{data}`；`data` 是同一个 JSON 对象，一份文件可以喂任一接口
- 顶层三段：`system` / `zones[]` / `inter_zonal`；功率单位万千瓦、电量单位万千瓦时；时序为 8760 小时（水电三条月曲线为 12 个值，加载时按月展开）
- **经济类键 scps 不读**：`system.static` 只取 `co2_emission_cap_t` / `re_utilization_target` / `mode`；火电（核电/煤电/气电/生物质）`static` 只取最小出力率、受阻率、`mode`、`maintenance_day`（核电另加 `p_min_ratio`）。燃料成本、排放因子与价格、`fom_*`、`inv_cost_wan_yuan_per_wan_kw`、`lifetime_years`、`discount_rate` 等全部忽略；psopt 读（目标函数与成本图）
- scps 不读的段：`zones[].csp / hydrogen / caes`；`demand_response` 的 `companies` 曲线型不映射（只认 scps 独有的 `units` 比例型）；`inter_zonal` 只读 `lines` 与 `inter_provincial_schedule`，不读 `inter_provincial_channels`。多余键互不干扰
- **煤电检修**：`static.maintenance_day` 必传（psopt 缺则校验报错；scps 未传检修计划时优化器要求 >0）。scps 可选传 `timeseries.maintenance_t`（8760 个 0/1 的检修计划），传了直接用；psopt 不读
- scps 要求 `system.hydrology_type` 必须存在——它用这个键判别数据是 psopt 格式，缺了直接 400

## 2. 四种模式由两个字段定义

`system.hydrology_type` 定年景（枯水年 = 来水偏枯 / 平水年 = 偏平），`system.static.mode` 定运行目标（safety = 安全保供 / prediction = 促进消纳）：

| # | `hydrology_type` | `mode` | scps 示例文件（examples/） | psopt | scps |
| --- | --- | --- | --- | --- | --- |
| 1 | 枯水年 | safety | hainan_kushui_2030.jsonc | 两字段都不读，纯标记 | 保供步骤链 |
| 2 | 枯水年 | prediction | hainan_kushui_2030_prediction.jsonc | 两字段都不读，纯标记 | 消纳步骤链 |
| 3 | 平水年 | safety | hainan_pingshui_2030.jsonc | 两字段都不读，纯标记 | 保供步骤链 |
| 4 | 平水年 | prediction | hainan_pingshui_2030_prediction.jsonc | 两字段都不读，纯标记 | 消纳步骤链 |

scps：`mode` 非法值 400、缺省 `safety`。

## 3. 四种模式之间哪些输入数据不同

对 scps 四份示例文件逐字段比对的结果（两个字段本身之外）：

| 变化项 | 不同的字段 | 示例里的差异 | psopt 读否 | scps 读否 |
| --- | --- | --- | --- | --- |
| 年景 枯水 ↔ 平水 | `zones[].hydro.units[].timeseries.avg_output_wan_kw_t`、`expected_output_wan_kw_t` | 4 台里 3 台的 12 个月值不同（最大差 1.2 / 3.2 万kW）；`forced_output_wan_kw_t` 四份相同 | 读 | 读 |
| 年景 | `zones[].load.timeseries.p_load_wan_kw_t` | 示例四份负荷相同——旧枯水请求的负荷是全 0 占位，转换时借用了平水负荷；后端按年景给不同负荷时以数据为准 | 读 | 读 |
| 模式 safety ↔ prediction | `zones[].coal.units[].timeseries.maintenance_t`（**可选**） | 示例文件传了：12 台各有 1344 个小时取值不同（检修周窗不同） | **不读**：传不传都按 `static.maintenance_day` 内部优化检修时点 | 传了直接用；**不传则按 `static.maintenance_day` 跑检修优化器自己排** |

**后端实际数据（psopt 格式）要注意的一点**：煤电段只有 `maintenance_day`（海南 9 天 ×9 台、32 天 ×3 台），`timeseries` 为空，没有 `maintenance_t`。所以按现在的格式，safety 与 prediction 两份数据除了 `mode` 标签没有别的差别——scps 靠 `mode` 换步骤链得到不同结果，psopt 两模式下结果会完全相同。要让 psopt 在两模式下结果不同，后端须在数据上给出差异（例如 `maintenance_day`），由用户定。

来源：scps `docs/experiment/01_input_sync.md`「四份场景输出与数据来源」；scps 读取范围见 `data/loader.py`，两字段用法见 scps `data/builder.py`（mode），psopt `src/` 无任何读取。
