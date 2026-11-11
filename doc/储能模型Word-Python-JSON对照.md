**储能模型 Word—Python—JSON 对照**

> 对照对象：Word《全部模型汇总-1103.docx》2.2.2“储能侧运行模型” / Python `src/models/storage.py`、`src/models/network.py`、`src/models/system.py`、`src/models/objective.py`、`src/data/validator.py` / JSON `examples/psopt_data_1030_已填充_标注版(1).json` 中的独立储能数据。
>
> 核对日期：2026-11-06。Word 当前没有单独规定储能输出字段，因此本文的“当前 Python 可提供的结果”只说明程序直接变量和可准确派生结果，不将其表述为 Word 明确要求的输出。

判定标记：`√` 表示 Python 与 Word 一致或数学等价；`×` 表示当前实现缺失或与 Word 不等价；`△` 表示当前数据条件下成立，但存在数据形态、适用范围或业务口径差异；`⚠` 表示工程扩展、临时假设或需要重点核实的数据问题。

# 一、电化学储能

## 1. 结论

- `storage.py` 已实现电化学储能的充放电功率、能量平衡、SOC 上下限、充放电互斥、热备用功率与能量限制、周期末能量闭环、固定运维成本和循环老化成本。
- Word 将初始储能量作为参数，当前 JSON 无法提供初始 SOC；Python 将 $E_i^{initial}$ 建为决策变量，由求解器在 SOC 上下限内联合确定，并要求周期末恢复至该求解值。
- 热备用持续时间直接采用单个调度时段长度 $\Delta t$，不需要 `reserve_duration_h` 字段。
- Word 按单位功率、单位容量固定运维单价计算固定运维成本；当前业务数据采用 `om_ratio_per_year` 占总投资比例的方法，两者成本参数形式不同。
- 电池净出力 $P^{dis}-P^{ch}$ 已进入分区功率平衡，`R_bat_hot` 已进入系统热备用汇总。

## 2. 符号、单位和程序对象

Word 使用省份 $p$、分区 $r$、设备 $i$ 和时段 $t$。Python 使用全局唯一 `uid` 标识省份、分区下的设备，变量索引简化为 `(uid, t)`。

| Word 符号 | 含义 | Python 对象 | 单位 |
| --- | --- | --- | --- |
| $P_{p,r,i,t}^{bat,ch}$ | 充电功率 | `P_bat_c[uid,t]` | 万千瓦 |
| $P_{p,r,i,t}^{bat,dis}$ | 放电功率 | `P_bat_d[uid,t]` | 万千瓦 |
| $E_{p,r,i,t}^{bat}$ | 时段末储能量 | `E_bat[uid,t]` | 万千瓦时 |
| $u_{p,r,i,t}^{bat,ch}$ | 充电状态 | `u_bat_c[uid,t]` | 0/1 |
| $u_{p,r,i,t}^{bat,dis}$ | 放电状态 | `u_bat_d[uid,t]` | 0/1 |
| $R_{p,r,i,t}^{bat}$ | 向上热备用容量 | `R_bat_hot[uid,t]` | 万千瓦 |
| $E_i^{bat,initial}$ | 初始储能量 | `E_bat_initial[uid]` | 万千瓦时 |
| $E_i^{bat,rated}$ | 额定能量容量 | `energy_wan_kwh` | 万千瓦时 |
| $P_i^{bat,rated}$ | 额定有功功率 | `power_wan_kw` | 万千瓦 |
| $\Delta t$ | 单个调度时段长度 | `system.timestep_h` | 小时 |

## 3. 输入数据对照

| # | 输入项 | Word 定义 | JSON 字段 | Python 用法 | 判定 |
| --- | --- | --- | --- | --- | --- |
| 1 | 设备标识 | 设备索引 $i$ | `uid` | 变量和约束索引 | 对应 |
| 2 | 额定功率 | $P_i^{bat,rated}$ | `power_wan_kw` | 充放电功率和备用上限 | 对应 |
| 3 | 额定容量 | $E_i^{bat,rated}$ | `energy_wan_kwh` | SOC 边界、老化成本 | 对应 |
| 4 | 充电效率 | $\eta_i^{bat,ch}$ | `static.eta_charge` | 能量平衡 | 对应 |
| 5 | 放电效率 | $\eta_i^{bat,dis}$ | `static.eta_discharge` | 能量平衡、备用能量限制 | 对应 |
| 6 | 单位时间损耗率 | $\sigma_i^{bat}$ | `static.self_discharge_per_h` | 相邻时段能量衰减 | 对应；当前 $\Delta t=1$ h |
| 7 | SOC 下限 | $SOC_i^{min}$ | `static.soc_min` | 时序储能量、初始储能量和备用可用能量下限 | 对应 |
| 8 | SOC 上限 | $SOC_i^{max}$ | `static.soc_max` | 最大储能量 | 对应 |
| 9 | 最大循环次数 | $N_i^{cycle}$ | `static.cycle_life` | 寿命损耗率 | 对应 |
| 10 | 单位功率投资 | $c_i^{bat,P}$ | `static.capex_power_wan_yuan_per_wan_kw` | 总投资和老化成本 | 对应 |
| 11 | 单位容量投资 | $c_i^{bat,E}$ | `static.capex_energy_wan_yuan_per_wan_kwh` | 总投资和老化成本 | 对应 |
| △12 | 固定运维比例 | Word 使用单位功率、容量运维单价 | `static.om_ratio_per_year` | 按总投资比例计取固定运维 | 参数形式不同，按当前业务口径实现 |
| 13 | 替换系数 | $k_i^{replace}$ | `static.replacement_factor` | 折算老化成本 | 对应 |
| △14 | 是否提供热备用 | Word 直接定义备用变量 | `static.can_provide_hot_reserve` | `false` 时固定 $R=0$ | 工程能力开关 |
| △15 | 初始储能量 | $E_i^{bat,initial}$ | JSON 无字段且当前不能提供 | 建为 `E_bat_initial` 决策变量，在 SOC 上下限内求解 | Word 参数转为变量，不新增 JSON 字段 |
| 16 | 备用持续时间 | Word 公式使用 $\Delta t$ | 无独立字段 | 使用 `system.timestep_h` | 对应，不需要 `reserve_duration_h` |

### 3.1 数据读取与校验

`DataValidator._check_storage()` 当前只直接检查电池功率、容量和充电效率是否为空。其余字段会在 `build_storage()` 中直接读取，若缺失会在建模阶段报错。当前校验强度低于模型实际字段需求，后续可在不改变业务口径的前提下补齐必需字段校验。

### 3.2 当前 JSON 数据快照

| 设备 | 功率 | 容量 | 充/放效率 | 自损耗率 | SOC 范围 | 循环寿命 | 运维比例 | 替换系数 | 热备用 |
| --- | ---: | ---: | --- | ---: | --- | ---: | ---: | ---: | --- |
| 2030海南储能 | 18 | 60 | 0.95 / 0.95 | 0.0002 | 0.05–0.95 | 6000 | 0.02 | 0.35 | 是 |

功率单位为万千瓦，容量单位为万千瓦时。当前初始及期末储能量由求解器在 $[60\times0.05,60\times0.95]=[3,57]$ 万千瓦时内确定。

## 4. 决策变量对照

| 变量 | Word | Python | 类型与边界 | 备注 |
| --- | --- | --- | --- | --- |
| 充电功率 | $P_{i,t}^{bat,ch}$ | `P_bat_c` | 连续，$P^{ch}\ge0$ | 进入系统负荷侧 |
| 放电功率 | $P_{i,t}^{bat,dis}$ | `P_bat_d` | 连续，$P^{dis}\ge0$ | 进入系统供给侧 |
| 储能量 | $E_{i,t}^{bat}$ | `E_bat` | 连续，$E\ge0$ | 受 SOC 上下限约束 |
| 充电状态 | $u_{i,t}^{bat,ch}$ | `u_bat_c` | 二进制 | 与放电状态互斥 |
| 放电状态 | $u_{i,t}^{bat,dis}$ | `u_bat_d` | 二进制 | 与充电状态互斥 |
| 热备用 | $R_{i,t}^{bat}$ | `R_bat_hot` | 连续，$R\ge0$ | 同时受功率和能量限制 |
| 初始储能量 | $E_i^{bat,initial}$ | `E_bat_initial` | 连续，$SOC^{min}E^{rated}\le E^{initial}\le SOC^{max}E^{rated}$ | 每台设备一个，由求解器确定 |

## 5. 运行约束对照

### 5.1 充放电模型 △

Word“二（1）充放电模型”：

$$E_{i,t}^{bat}=(1-\sigma_i^{bat})E_{i,t-1}^{bat}+\left(\eta_i^{bat,ch}P_{i,t}^{bat,ch}-\frac{P_{i,t}^{bat,dis}}{\eta_i^{bat,dis}}\right)\Delta t$$

Python 的 `bat_soc_bal_<uid>_<t>` 与上述公式一致。首时段 `bat_soc_init_<uid>_0` 以决策变量 `E_bat_initial` 代替 $E_{i,-1}$；该变量由 `bat_initial_min/max` 约束在 SOC 上下限内。

### 5.2 储能量上下限约束 √

$$SOC_i^{min}E_i^{bat,rated}\le E_{i,t}^{bat}\le SOC_i^{max}E_i^{bat,rated}$$

Python 拆成 `bat_soc_min_<uid>_<t>` 和 `bat_soc_max_<uid>_<t>`，与 Word 等价。

### 5.3 充电功率约束 √

$$0\le P_{i,t}^{bat,ch}\le P_i^{bat,rated}u_{i,t}^{bat,ch}$$

上限由 `bat_ch_max_<uid>_<t>` 实现，非负性由变量下界实现。

### 5.4 放电功率及热备用约束 √

$$0\le P_{i,t}^{bat,dis}\le P_i^{bat,rated}u_{i,t}^{bat,dis}$$

$$P_{i,t}^{bat,dis}+R_{i,t}^{bat}\le P_i^{bat,rated}(1-u_{i,t}^{bat,ch})$$

Python 对应 `bat_dis_max_<uid>_<t>` 和 `bat_hot_power_<uid>_<t>`。当 `can_provide_hot_reserve=false` 时，工程约束 `bat_hot_disabled_<uid>_<t>` 固定 $R=0$。

### 5.5 热备用能量可用性约束 √

$$R_{i,t}^{bat}\Delta t\le\eta_i^{bat,dis}\left(E_{i,t}^{bat}-SOC_i^{min}E_i^{bat,rated}\right)$$

Python 的 `bat_hot_energy_<uid>_<t>` 使用系统时间步长 `dt`，不读取额外备用持续时间字段。

### 5.6 充放电互斥约束 √

$$u_{i,t}^{bat,ch}+u_{i,t}^{bat,dis}\le1$$

Python 对应 `bat_mutex_<uid>_<t>`；两个状态均为 0 时设备待机。

### 5.7 初始及周期末储能量约束 △

Word 要求：

$$E_{i,T}^{bat}=E_i^{bat,initial}$$

Python 的 `bat_soc_final_<uid>_<T>` 建立 $E_{i,T}^{bat}=E_i^{bat,initial}$ 周期闭环。因 JSON 不能提供初始 SOC，`E_bat_initial` 由求解器确定，并受 $SOC_i^{min}E_i^{rated}\le E_i^{initial}\le SOC_i^{max}E_i^{rated}$ 约束。

## 6. 系统功率平衡与备用衔接

### 6.1 分区功率平衡 √

`network.py` 将电池净出力加入分区供给表达式：

$$P_{i,t}^{bat,net}=P_{i,t}^{bat,dis}-P_{i,t}^{bat,ch}$$

### 6.2 系统热备用衔接 △

`system.py` 已将 `R_bat_hot` 加入系统热备用汇总。电池备用变量本身已受到功率和能量约束；但系统当前使用“热备用与冷备用合计满足总需求、冷备用另设下限”的形式，允许超额冷备用补足热备用缺口，与 Word 分别设置热、冷备用下限的写法不完全等价。

## 7. 成本与系统目标函数对照

### 7.1 循环老化成本 √

Word 的计算链为：

$$E_i^{throughput}=\sum_t(P_{i,t}^{bat,ch}+P_{i,t}^{bat,dis})\Delta t$$

$$N_i^{eq}=\frac{E_i^{throughput}}{2E_i^{bat,rated}},\qquad L_i=\frac{N_i^{eq}}{N_i^{cycle}}$$

$$C_i^{bat,deg}=k_i^{replace}\left(c_i^{bat,P}P_i^{bat,rated}+c_i^{bat,E}E_i^{bat,rated}\right)L_i$$

Python 将以上公式合并成逐时等价成本并累加，数学上与 Word 一致。

### 7.2 固定运行维护成本 △

Word 使用单位功率、单位容量固定运维单价。当前 Python 按已确认的数据口径计算：

$$C_i^{bat,FOM}=r_i^{OM}\left(c_i^{bat,P}P_i^{bat,rated}+c_i^{bat,E}E_i^{bat,rated}\right)$$

该方法与当前 JSON 对应，但不是 Word 原有的固定运维参数形式。

### 7.3 目标函数组装 √

`build_storage()` 返回电池老化成本和固定运维成本，随后由 `build_objective()` 与其他电源、储能及负荷侧成本统一汇总为系统总成本最小化目标。

## 8. 当前边界处理和建模假设

- 初始 SOC 不读取 JSON，也不固定为 `soc_min`；由求解器在 `[soc_min, soc_max]` 内确定，期末恢复至同一求解值。
- 热备用能量可用性仍以 `soc_min*energy_wan_kwh` 为安全下限，不以初始储能量为下限。
- 热备用持续时间采用一个调度时段 `dt`。
- `can_provide_hot_reserve=false` 时热备用固定为零。
- 固定运维采用 `om_ratio_per_year` 比例法。
- 年度固定运维当前不按调试脚本截取的 24 小时时长折算。

## 9. 当前 Python 可提供的结果

Word 没有单独规定输出字段。当前 Python 可直接或派生得到：

| 结果 | 当前模型对应 | 类型 | 单位 |
| --- | --- | --- | --- |
| 充电功率 | `P_bat_c[(uid,t)]` | 直接变量 | 万千瓦 |
| 放电功率 | `P_bat_d[(uid,t)]` | 直接变量 | 万千瓦 |
| 储能量 | `E_bat[(uid,t)]` | 直接变量 | 万千瓦时 |
| 充/放电状态 | `u_bat_c`、`u_bat_d` | 直接变量 | 0/1 |
| 热备用 | `R_bat_hot[(uid,t)]` | 直接变量 | 万千瓦 |
| 初始储能量 | `E_bat_initial[(uid,)]` | 直接变量 | 万千瓦时 |
| 初始 SOC | $E_i^{bat,initial}/E_i^{bat,rated}$ | 派生 | 比例 |
| SOC | $E_{i,t}^{bat}/E_i^{bat,rated}$ | 派生 | 比例 |
| 老化成本 | 按第 7.1 节公式 | 派生 | 万元 |
| 固定运维成本 | 按第 7.2 节公式 | 派生 | 万元 |

## 10. 校验记录

- 当前 JSON：1 台电化学储能，8760 小时，时间步长 1 小时。
- 24 小时独立构建：145 个变量、195 条约束。
- 变量构成：6 组逐时变量共 144 个，另有 1 个单机初始储能量变量。
- 约束构成：8 类逐时约束共 192 条、1 条期末闭环约束及 2 条初始储能量边界约束。
- 24 小时独立求解状态：`OPTIMAL`。

## 11. 当前差异与后续事项

| 优先级 | 项目 | 当前状态 | 建议 |
| --- | --- | --- | --- |
| 低 | 初始 SOC 口径 | Word 将其写为参数，JSON 当前不能提供，Python 将其作为有界决策变量 | 保持当前求解口径；结果输出时同时报告 `E_bat_initial` 及派生初始 SOC |
| 中 | 固定运维口径 | Python 使用投资比例法，Word 使用功率/容量单价法 | 在 Word 中补充当前比例法口径，或明确两种方法的适用场景 |
| 中 | 字段校验 | Validator 未覆盖建模所需全部电池字段 | 补齐必需字段、效率范围、SOC 范围和成本非负校验 |
| 低 | 短周期固定运维 | 24 小时调试仍计取年度固定成本 | 若支持短周期独立经济评价，明确是否按时长折算 |

# 二、氢储能

## 1. 结论

- `storage.py` 已实现电解槽功率、燃料电池功率、制氢与发电互斥、储氢质量平衡、储氢容量上下限、可用状态、周期末储氢量闭环以及关键设备更换成本。
- JSON 的电解效率单位为 kg/万千瓦时，燃料电池效率单位为 kWh/kg，已包含 Word 中效率与氢气低位发热量的组合换算。
- Word 未设置电解槽最小运行功率，因此当前不使用 JSON 中的 `electrolyzer_p_min_ratio`。
- 三个固定运维字段当前为 `null`，Python 暂按零处理；Word 中存在变动运维成本，但 JSON 没有相应字段，当前同样按零处理。
- 氢储能净出力已进入分区功率平衡，当前没有建立氢储能热备用变量。

## 2. 符号、单位和程序对象

| Word 符号 | 含义 | Python 对象 | 单位 |
| --- | --- | --- | --- |
| $P_{i,t}^{h2,el}$ | 电解槽制氢用电功率 | `P_h2_el[uid,t]` | 万千瓦 |
| $P_{i,t}^{h2,gen}$ | 氢气发电功率 | `P_h2_fc[uid,t]` | 万千瓦 |
| $M_{i,t}^{h2}$ | 时段末储氢质量 | `H2_tank[uid,t]` | kg |
| $M_i^{h2,initial}$ | 初始储氢质量 | `H2_initial[uid]` | kg |
| $u_{i,t}^{h2,el}$ | 电解槽运行状态 | `u_h2_el[uid,t]` | 0/1 |
| $u_{i,t}^{h2,gen}$ | 氢气发电设备运行状态 | `u_h2_fc[uid,t]` | 0/1 |
| $m_{i,t}^{h2,prod}$ | 时段制氢质量 | `h2_produced` 表达式 | kg |
| $m_{i,t}^{h2,cons}$ | 时段发电耗氢质量 | `h2_consumed` 表达式 | kg |
| $M_i^{h2,rated}$ | 额定储氢容量 | `tank_capacity_kg` | kg |

## 3. 输入数据对照

| # | 输入项 | Word 定义 | JSON 字段 | Python 用法 | 判定 |
| --- | --- | --- | --- | --- | --- |
| 1 | 电解槽额定功率 | $P_i^{h2,el,rated}$ | `electrolyzer_power_wan_kw` | 电解槽功率上限、固定运维 | 对应 |
| △2 | 电解制氢效率 | $\eta_i^{h2,el}$ 与 $LHV_{H2}$ | `electrolyzer_efficiency_kg_per_wan_kwh` | 直接换算制氢质量 | 参数已组合，数学含义对应 |
| 3 | 电解槽寿命电量 | $E_i^{h2,el,life}$ | `electrolyzer_life_wan_kwh` | 电解槽寿命损耗比例 | 对应 |
| 4 | 电解槽更换成本 | $C_i^{h2,el,replace}$ | `electrolyzer_replacement_cost_wan_yuan` | 关键设备更换成本 | 对应 |
| 5 | 储氢容量 | $M_i^{h2,rated}$ | `tank_capacity_kg` | SOT 边界、固定运维 | 对应 |
| 6 | SOT 上下限 | $SOT_i^{min},SOT_i^{max}$ | `tank_sot_min`、`tank_sot_max` | 储氢质量边界 | 对应 |
| 7 | 储氢损耗率 | $\sigma_i^{h2}$ | `tank_self_discharge_per_h` | 储氢质量平衡 | 对应；当前 $\Delta t=1$ h |
| 8 | 发电设备额定功率 | $P_i^{h2,gen,rated}$ | `fuelcell_power_wan_kw` | 发电功率上限、固定运维 | 对应 |
| △9 | 发电效率 | $\eta_i^{h2,gen}$ 与 $LHV_{H2}$ | `fuelcell_efficiency_kwh_per_kg` | 直接换算耗氢质量 | 参数已组合，数学含义对应 |
| 10 | 发电设备寿命电量 | $E_i^{h2,gen,life}$ | `fuelcell_life_wan_kwh` | 发电设备寿命损耗比例 | 对应 |
| 11 | 发电设备更换成本 | $C_i^{h2,gen,replace}$ | `fuelcell_replacement_cost_wan_yuan` | 关键设备更换成本 | 对应 |
| △12 | 三项固定运维单价 | 电解槽、发电设备、储氢设施固定运维 | 三个 `fom_*` 字段 | `null` 时使用 0 | 字段存在但当前无数值 |
| ×13 | 两项变动运维单价 | 电解槽和发电设备单位电量变动运维 | JSON 无字段 | 当前取零 | Word 有公式，数据缺失 |
| ⚠14 | 电解槽最小功率率 | Word 未设置 | `electrolyzer_p_min_ratio` | Python 不读取 | 额外工程参数，当前忽略 |
| △15 | 设备可用状态 | Word 额定功率公式未单列 | `timeseries.available_t` | 同时限制电解和发电状态 | 工程扩展 |
| △16 | 初始储氢质量 | $M_i^{h2,initial}$ | JSON 无字段且当前不能提供 | 建为 `H2_initial` 决策变量，在 SOT 上下限内求解 | Word 参数转为变量，不新增 JSON 字段 |

### 3.1 数据读取与校验

`DataValidator._check_storage()` 当前只检查电解槽功率和燃料电池功率是否为空，没有覆盖储氢容量、效率、寿命、更换成本、SOT 范围、损耗率和可用状态曲线。三个固定运维字段允许为 `null`，在建模时通过 `or 0.0` 转为零。

### 3.2 当前 JSON 数据快照

| 设备 | 电解槽功率 | 制氢效率 | 储氢容量 | SOT 范围 | 损耗率 | 燃料电池功率 | 发电效率 |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| 氢储能1 | 5 | 200 kg/万kWh | 20000 kg | 0.05–0.95 | 0.0001 | 2 | 18 kWh/kg |

电解槽寿命电量为 300000 万千瓦时、更换成本 8000 万元；燃料电池寿命电量为 80000 万千瓦时、更换成本 5000 万元。三个固定运维字段均为 `null`，`available_t` 的 8760 个值均为 1。

当前初始及期末储氢质量由求解器在 $[20000\times0.05,20000\times0.95]=[1000,19000]$ kg 内确定。

## 4. 决策变量对照

| 变量 | Word | Python | 类型与边界 | 备注 |
| --- | --- | --- | --- | --- |
| 电解槽功率 | $P_{i,t}^{h2,el}$ | `P_h2_el` | 连续，非负 | 系统用电 |
| 发电功率 | $P_{i,t}^{h2,gen}$ | `P_h2_fc` | 连续，非负 | 系统供电 |
| 储氢质量 | $M_{i,t}^{h2}$ | `H2_tank` | 连续，非负 | 核心状态变量 |
| 电解槽状态 | $u_{i,t}^{h2,el}$ | `u_h2_el` | 二进制 | 与发电状态互斥 |
| 发电状态 | $u_{i,t}^{h2,gen}$ | `u_h2_fc` | 二进制 | 与电解状态互斥 |
| 初始储氢质量 | $M_i^{h2,initial}$ | `H2_initial` | 连续，$SOT^{min}M^{rated}\le M^{initial}\le SOT^{max}M^{rated}$ | 每台设备一个，由求解器确定 |

制氢质量和耗氢质量在 Python 中是局部表达式，不建立独立决策变量。

## 5. 运行约束对照

### 5.1 电解槽制氢模型 √

Word：

$$m_{i,t}^{h2,prod}=\frac{P_{i,t}^{h2,el}\eta_i^{h2,el}\Delta t}{LHV_{H2}}$$

当前 JSON 已将 $\eta^{el}/LHV_{H2}$ 折算为 kg/万千瓦时，因此 Python 使用：

$$m_{i,t}^{h2,prod}=P_{i,t}^{h2,el}\eta_i^{kg/万kWh}\Delta t$$

功率约束为 $0\le P_{i,t}^{h2,el}\le P_i^{h2,el,rated}u_{i,t}^{h2,el}$，对应 `h2_el_max_<uid>_<t>`。

### 5.2 氢气发电模型 √

Word：

$$m_{i,t}^{h2,cons}=\frac{P_{i,t}^{h2,gen}\Delta t}{\eta_i^{h2,gen}LHV_{H2}}$$

JSON 已将 $\eta^{gen}LHV_{H2}$ 折算为 kWh/kg。由于 Python 功率单位是万千瓦，代码使用：

$$m_{i,t}^{h2,cons}=\frac{P_{i,t}^{h2,gen}\Delta t\times10000}{\eta_i^{kWh/kg}}$$

功率约束为 $0\le P_{i,t}^{h2,gen}\le P_i^{h2,gen,rated}u_{i,t}^{h2,gen}$，对应 `h2_fc_max_<uid>_<t>`。

### 5.3 储氢质量平衡约束 △

$$M_{i,t}^{h2}=(1-\sigma_i^{h2})M_{i,t-1}^{h2}+m_{i,t}^{h2,prod}-m_{i,t}^{h2,cons}$$

`h2_bal_<uid>_<t>` 与 Word 一致；首时段 `h2_bal_init_<uid>_0` 以决策变量 `H2_initial` 代替上一时段储氢量，该变量由 `h2_initial_min/max` 约束在 SOT 上下限内。

### 5.4 储氢容量上下限约束 √

$$SOT_i^{min}M_i^{h2,rated}\le M_{i,t}^{h2}\le SOT_i^{max}M_i^{h2,rated}$$

Python 对应 `h2_sot_min_<uid>_<t>` 和 `h2_sot_max_<uid>_<t>`。

### 5.5 制氢与发电互斥约束 √

$$u_{i,t}^{h2,el}+u_{i,t}^{h2,gen}\le1$$

Python 对应 `h2_mutex_<uid>_<t>`。

### 5.6 可用状态约束 △

Python 额外建立 $u_{i,t}^{h2,el}\le available_{i,t}$ 和 $u_{i,t}^{h2,gen}\le available_{i,t}$，对应 `h2_el_available` 和 `h2_fc_available`。这是 JSON 时序可用状态形成的工程约束，不是 Word 额定功率公式中的独立约束。

### 5.7 初始及周期末储氢量约束 △

Word 要求 $M_{i,T}^{h2}=M_i^{h2,initial}$。Python 建立相同闭环；因 JSON 不能提供初始 SOT，`H2_initial` 由求解器在储氢容量上下限内确定。

## 6. 系统功率平衡与备用衔接

### 6.1 分区功率平衡 √

`network.py` 使用：

$$P_{i,t}^{h2,net}=P_{i,t}^{h2,gen}-P_{i,t}^{h2,el}$$

### 6.2 热备用 ×

Word 物理描述提到氢储能可提供一定向上热备用，但当前氢储能约束部分没有对应备用变量和备用约束，Python 也未建立氢储能热备用。因此当前系统备用汇总不包含氢储能。

## 7. 成本与系统目标函数对照

### 7.1 固定运行维护成本 △

$$C_i^{h2,FOM}=c_i^{el,FOM}P_i^{el,rated}+c_i^{gen,FOM}P_i^{gen,rated}+c_i^{tank,FOM}M_i^{rated}$$

Python 已实现该公式，但当前三个单价均为 `null`，因此实际成本为零。

### 7.2 变动运行维护成本 ×

Word：

$$C_i^{h2,VOM}=\sum_t\left(c_i^{el,VOM}P_{i,t}^{el}+c_i^{gen,VOM}P_{i,t}^{gen}\right)\Delta t$$

当前 JSON 无两项单价字段，Python 未计算该成本，当前口径为零。

### 7.3 关键设备寿命更换成本 √

$$C_i^{h2,rep}=C_i^{el,replace}\frac{\sum_tP_{i,t}^{el}\Delta t}{E_i^{el,life}}+C_i^{gen,replace}\frac{\sum_tP_{i,t}^{gen}\Delta t}{E_i^{gen,life}}$$

Python 按时段累加两项等价成本，与 Word 数学含义一致。

### 7.4 目标函数组装 △

当前进入目标函数的是固定运维成本和关键设备更换成本；Word 定义的变动运维成本因无数据暂为零。

## 8. 当前边界处理和建模假设

- 初始 SOT 不读取 JSON，也不固定为 `tank_sot_min`；由求解器在 `[tank_sot_min, tank_sot_max]` 内确定，期末恢复至同一求解值。
- `electrolyzer_p_min_ratio` 属于额外工程参数，当前不进入模型。
- 三项固定运维字段为 `null` 时按零处理。
- 两项变动运维成本因无 JSON 字段暂取零。
- `available_t=0` 时同时禁止制氢和发电。
- 当前只按燃料电池参数建模，未区分氢燃机技术分支。

## 9. 当前 Python 可提供的结果

| 结果 | 当前模型对应 | 类型 | 单位 |
| --- | --- | --- | --- |
| 电解槽功率 | `P_h2_el[(uid,t)]` | 直接变量 | 万千瓦 |
| 发电功率 | `P_h2_fc[(uid,t)]` | 直接变量 | 万千瓦 |
| 储氢质量 | `H2_tank[(uid,t)]` | 直接变量 | kg |
| 初始储氢质量 | `H2_initial[(uid,)]` | 直接变量 | kg |
| 初始 SOT | $M_i^{h2,initial}/M_i^{h2,rated}$ | 派生 | 比例 |
| 电解/发电状态 | `u_h2_el`、`u_h2_fc` | 直接变量 | 0/1 |
| 制氢质量 | `P_h2_el*eta_el*dt` | 派生 | kg |
| 发电耗氢质量 | `P_h2_fc*dt*10000/eta_fc` | 派生 | kg |
| SOT | $M_{i,t}^{h2}/M_i^{rated}$ | 派生 | 比例 |
| 固定运维成本 | 第 7.1 节公式 | 派生 | 万元 |
| 设备更换成本 | 第 7.3 节公式 | 派生 | 万元 |

## 10. 校验记录

- 当前 JSON：1 台氢储能，8760 个 `available_t` 均为 1。
- 24 小时独立构建：121 个变量、195 条约束。
- 变量构成：5 组逐时变量共 120 个，另有 1 个单机初始储氢质量变量。
- 约束构成：8 类逐时约束共 192 条、1 条期末闭环约束及 2 条初始储氢质量边界约束。
- 24 小时独立求解状态：`OPTIMAL`。

## 11. 当前差异与后续事项

| 优先级 | 项目 | 当前状态 | 建议 |
| --- | --- | --- | --- |
| 高 | 变动运维成本 | Word 有公式，JSON 无单价字段，Python 暂取零 | 后续取得数据后再增加字段和成本项 |
| 中 | 固定运维数据 | 三个字段均为 `null` | 补充正式数据；当前零成本仅为临时口径 |
| 低 | 初始 SOT 口径 | Word 将其写为参数，JSON 当前不能提供，Python 将其作为有界决策变量 | 保持当前求解口径；结果输出时同时报告 `H2_initial` 及派生初始 SOT |
| 中 | 热备用 | 物理描述提及，但没有完整约束和程序变量 | 若需参与备用，先在 Word 明确功率和氢量可用性公式 |
| 中 | 字段校验 | Validator 只检查两个功率字段 | 补齐容量、效率、寿命、SOT 和时序曲线校验 |

# 三、压缩空气储能

## 1. 结论

- `storage.py` 已实现压缩机充电、膨胀机发电、能量平衡、储能量上下限、充放电互斥、周期末能量闭环、固定运维、变动运维及补燃燃料成本。
- Word 分别定义压缩机额定功率和膨胀机额定功率，当前 JSON 只有 `power_wan_kw`，Python 暂将其同时用于充电和放电上限。
- Word 能量平衡包含储气损耗率，当前 JSON 没有该字段，Python 暂按零损耗处理。
- 当前设备燃料消耗系数为零，因此补燃燃料成本为零，对应先进绝热式或不考虑外部补燃的运行口径。
- CAES 净出力已进入分区功率平衡，当前没有建立热备用变量。

## 2. 符号、单位和程序对象

| Word 符号 | 含义 | Python 对象 | 单位 |
| --- | --- | --- | --- |
| $P_{i,t}^{caes,comp}$ | 压缩机充电功率 | `P_caes_c[uid,t]` | 万千瓦 |
| $P_{i,t}^{caes,exp}$ | 膨胀机发电功率 | `P_caes_d[uid,t]` | 万千瓦 |
| $E_{i,t}^{caes}$ | 时段末等效储能量 | `E_caes[uid,t]` | 万千瓦时 |
| $E_i^{caes,initial}$ | 初始等效储能量 | `E_caes_initial[uid]` | 万千瓦时 |
| $u_{i,t}^{caes,comp}$ | 压缩机运行状态 | `u_caes_c[uid,t]` | 0/1 |
| $u_{i,t}^{caes,exp}$ | 膨胀发电状态 | `u_caes_d[uid,t]` | 0/1 |
| $E_i^{caes,rated}$ | 额定等效储能容量 | `energy_wan_kwh` | 万千瓦时 |

## 3. 输入数据对照

| # | 输入项 | Word 定义 | JSON 字段 | Python 用法 | 判定 |
| --- | --- | --- | --- | --- | --- |
| △1 | 压缩机额定功率 | $P_i^{caes,comp,rated}$ | `power_wan_kw` | 充电功率上限 | 当前与放电共用字段 |
| △2 | 膨胀机额定功率 | $P_i^{caes,exp,rated}$ | `power_wan_kw` | 放电功率上限 | 当前与充电共用字段 |
| 3 | 额定等效容量 | $E_i^{caes,rated}$ | `energy_wan_kwh` | 能量边界 | 对应 |
| 4 | 压缩效率 | $\eta_i^{caes,comp}$ | `static.eta_charge` | 能量平衡 | 对应 |
| 5 | 膨胀效率 | $\eta_i^{caes,exp}$ | `static.eta_discharge` | 能量平衡 | 对应 |
| 6 | SOC 上下限 | $SOC_i^{min},SOC_i^{max}$ | `static.soc_min`、`soc_max` | 时序及初始能量边界 | 对应 |
| ×7 | 等效能量损耗率 | $\sigma_i^{caes}$ | JSON 无字段 | 当前取零 | Word 有参数，数据缺失 |
| △8 | 功率侧固定运维 | Word 分压缩机和膨胀机单价 | `om_power_wan_yuan_per_wan_kw_year` | 与共享功率相乘 | 当前合并为一个功率侧单价 |
| 9 | 容量侧固定运维 | 储气设施单位容量运维 | `om_energy_wan_yuan_per_wan_kwh_year` | 与额定容量相乘 | 对应 |
| 10 | 充/放电变动运维 | 两项单位电量运维 | `vom_charge_*`、`vom_discharge_*` | 与充放电量相乘 | 对应 |
| 11 | 单位发电燃料耗量 | $q_i^{fuel}$ | `fuel_consumption_per_wan_kwh` | 补燃燃料成本 | 对应；当前为零 |
| 12 | 燃料价格 | $c_i^{fuel}$ | `fuel_price_wan_yuan_per_unit` | 补燃燃料成本 | 对应 |
| △13 | 初始等效储能量 | $E_i^{caes,initial}$ | JSON 无字段且当前不能提供 | 建为 `E_caes_initial` 决策变量，在 SOC 上下限内求解 | Word 参数转为变量，不新增 JSON 字段 |

### 3.1 数据读取与校验

`DataValidator._check_storage()` 当前只检查 CAES 功率和能量字段是否为空，尚未校验效率、SOC 范围、运维成本和燃料参数。

### 3.2 当前 JSON 数据快照

| 设备 | 共享功率 | 容量 | 充/放效率 | SOC 范围 | 功率/容量固定运维 | 充/放变动运维 | 燃料耗量 |
| --- | ---: | ---: | --- | --- | --- | --- | ---: |
| 压空储能1 | 10 | 40 | 0.80 / 0.72 | 0.05–0.95 | 30 / 5 | 0.05 / 0.05 | 0 |

功率单位为万千瓦，容量单位为万千瓦时，运维单价按 JSON 字段单位计。当前初始及期末等效储能量由求解器在 $[40\times0.05,40\times0.95]=[2,38]$ 万千瓦时内确定。

## 4. 决策变量对照

| 变量 | Word | Python | 类型与边界 | 备注 |
| --- | --- | --- | --- | --- |
| 压缩功率 | $P_{i,t}^{caes,comp}$ | `P_caes_c` | 连续，非负 | 系统用电 |
| 膨胀发电功率 | $P_{i,t}^{caes,exp}$ | `P_caes_d` | 连续，非负 | 系统供电 |
| 等效储能量 | $E_{i,t}^{caes}$ | `E_caes` | 连续，非负 | 核心状态变量 |
| 压缩状态 | $u_{i,t}^{caes,comp}$ | `u_caes_c` | 二进制 | 与发电状态互斥 |
| 发电状态 | $u_{i,t}^{caes,exp}$ | `u_caes_d` | 二进制 | 与压缩状态互斥 |
| 初始等效储能量 | $E_i^{caes,initial}$ | `E_caes_initial` | 连续，$SOC^{min}E^{rated}\le E^{initial}\le SOC^{max}E^{rated}$ | 每台设备一个，由求解器确定 |

## 5. 运行约束对照

### 5.1 压缩空气储能量平衡约束 △

Word：

$$E_{i,t}^{caes}=(1-\sigma_i^{caes})E_{i,t-1}^{caes}+\eta_i^{comp}P_{i,t}^{comp}\Delta t-\frac{P_{i,t}^{exp}}{\eta_i^{exp}}\Delta t$$

Python 的 `caes_soc_bal_<uid>_<t>` 使用相同充放效率关系，但因无损耗字段取 $\sigma_i^{caes}=0$；首时段以决策变量 `E_caes_initial` 代替上一时段储能量。

### 5.2 储能量上下限约束 √

$$SOC_i^{min}E_i^{caes,rated}\le E_{i,t}^{caes}\le SOC_i^{max}E_i^{caes,rated}$$

Python 对应 `caes_soc_min` 和 `caes_soc_max`。

### 5.3 压缩机充电功率约束 △

$$0\le P_{i,t}^{caes,comp}\le P_i^{caes,comp,rated}u_{i,t}^{caes,comp}$$

Python 对应 `caes_ch_max`，但额定压缩功率使用共享 `power_wan_kw`。

### 5.4 膨胀机放电功率约束 △

$$0\le P_{i,t}^{caes,exp}\le P_i^{caes,exp,rated}u_{i,t}^{caes,exp}$$

Python 对应 `caes_dis_max`，额定膨胀发电功率同样使用共享 `power_wan_kw`。

### 5.5 充放电互斥约束 √

$$u_{i,t}^{caes,comp}+u_{i,t}^{caes,exp}\le1$$

Python 对应 `caes_mutex`。

### 5.6 初始及周期末储能量约束 △

Word 要求 $E_{i,T}^{caes}=E_i^{caes,initial}$。Python 建立相同闭环；因 JSON 不能提供初始 SOC，`E_caes_initial` 由求解器在 SOC 上下限内确定。

## 6. 系统功率平衡与备用衔接

### 6.1 分区功率平衡 √

`network.py` 使用：

$$P_{i,t}^{caes,net}=P_{i,t}^{caes,exp}-P_{i,t}^{caes,comp}$$

### 6.2 热备用

Word 当前 CAES 约束部分未定义备用变量，Python 也未建立 CAES 热备用，系统备用汇总中不包含 CAES。

## 7. 成本与系统目标函数对照

### 7.1 固定运行维护成本 △

Word 分别按压缩机功率、膨胀机功率和储气容量计取。当前 Python 使用合并口径：

$$C_i^{caes,FOM}=c_i^{power,FOM}P_i^{shared}+c_i^{energy,FOM}E_i^{rated}$$

### 7.2 变动运行维护成本 √

$$C_i^{caes,VOM}=\sum_t\left(c_i^{comp,VOM}P_{i,t}^{comp}+c_i^{exp,VOM}P_{i,t}^{exp}\right)\Delta t$$

Python 与 Word 一致。

### 7.3 补燃燃料成本 √

$$C_i^{caes,fuel}=\sum_tc_i^{fuel}q_i^{fuel}P_{i,t}^{exp}\Delta t$$

当前 $q_i^{fuel}=0$，所以该项为零。

### 7.4 目标函数组装 √

固定运维、变动运维和补燃燃料成本由 `build_storage()` 返回并进入系统总目标函数。

## 8. 当前边界处理和建模假设

- 初始 SOC 不读取 JSON，也不固定为 `soc_min`；由求解器在 `[soc_min, soc_max]` 内确定，期末恢复至同一求解值。
- 等效储能损耗率因无字段暂取零。
- 压缩机和膨胀机额定功率统一使用 `power_wan_kw`。
- 功率侧固定运维使用一个合并单价。
- `fuel_consumption_per_wan_kwh=0` 时补燃成本自动为零。

## 9. 当前 Python 可提供的结果

| 结果 | 当前模型对应 | 类型 | 单位 |
| --- | --- | --- | --- |
| 压缩功率 | `P_caes_c[(uid,t)]` | 直接变量 | 万千瓦 |
| 膨胀发电功率 | `P_caes_d[(uid,t)]` | 直接变量 | 万千瓦 |
| 等效储能量 | `E_caes[(uid,t)]` | 直接变量 | 万千瓦时 |
| 初始等效储能量 | `E_caes_initial[(uid,)]` | 直接变量 | 万千瓦时 |
| 初始 SOC | $E_i^{caes,initial}/E_i^{caes,rated}$ | 派生 | 比例 |
| 压缩/发电状态 | `u_caes_c`、`u_caes_d` | 直接变量 | 0/1 |
| SOC | $E_{i,t}^{caes}/E_i^{rated}$ | 派生 | 比例 |
| 固定、变动运维成本 | 第 7.1、7.2 节公式 | 派生 | 万元 |
| 补燃燃料成本 | 第 7.3 节公式 | 派生 | 万元 |

## 10. 校验记录

- 当前 JSON：1 台压缩空气储能。
- 24 小时独立构建：121 个变量、147 条约束。
- 变量构成：5 组逐时变量共 120 个，另有 1 个单机初始等效储能量变量。
- 约束构成：6 类逐时约束共 144 条、1 条期末闭环约束及 2 条初始储能量边界约束。
- 24 小时独立求解状态：`OPTIMAL`。

## 11. 当前差异与后续事项

| 优先级 | 项目 | 当前状态 | 建议 |
| --- | --- | --- | --- |
| 中 | 独立充放电额定功率 | Word 分开定义，JSON 当前共用 | 后续需要差异化时拆分压缩机和膨胀机功率字段 |
| 中 | 等效储能损耗率 | Word 有参数，JSON 缺失，Python 取零 | 若取得正式数据，增加损耗率字段 |
| 低 | 初始 SOC 口径 | Word 将其写为参数，JSON 当前不能提供，Python 将其作为有界决策变量 | 保持当前求解口径；结果输出时同时报告 `E_caes_initial` 及派生初始 SOC |
| 中 | 固定运维参数 | Word 分三项，当前合并为功率侧和容量侧两项 | 明确当前单价是否已聚合压缩机、膨胀机及配套设备成本 |
| 中 | 字段校验 | Validator 只检查功率和能量 | 补齐效率、SOC、成本和燃料参数校验 |

# 四、抽水蓄能

## 1. 结论

- `storage.py` 已实现计划检修、发电功率、定速抽水功率、单机抽发互斥、分区抽发方向一致性、热备用功率与能量限制、储能量平衡、SOC 上下限、周期末能量闭环和固定运维成本。
- 当前 JSON 的 `pump_mode` 为 `fixed_speed`，Python 按 $P^{pump}=P^{rated}u^{pump}$ 建模。
- Word 对变速机组要求最小、最大抽水功率，当前 JSON 没有相应字段；出现 `variable_speed` 时 Validator 和模型构建均明确报错。
- Word 将初始上水库等效储能量作为参数，当前 JSON 无法提供初始 SOC；Python 将其建为决策变量，由求解器在 SOC 上下限内联合确定。
- 抽蓄净出力已进入分区功率平衡，`R_ps_hot` 已进入系统热备用汇总。
- 当前检修曲线包含 672 个 0 和 8088 个 1；Python 将 1 解释为检修停机，因此会使机组全年大部分时段不可用，该数据语义需要重点核实。

## 2. 符号、单位和程序对象

| Word 符号 | 含义 | Python 对象 | 单位 |
| --- | --- | --- | --- |
| $P_{i,t}^{ps,g}$ | 发电功率 | `P_ps_g[uid,t]` | 万千瓦 |
| $P_{i,t}^{ps,p}$ | 抽水功率 | `P_ps_p[uid,t]` | 万千瓦 |
| $E_{i,t}^{ps}$ | 时段末上水库等效储能量 | `E_ps[uid,t]` | 万千瓦时 |
| $E_i^{ps,initial}$ | 初始上水库等效储能量 | `E_ps_initial[uid]` | 万千瓦时 |
| $u_{i,t}^{ps,g}$ | 单机发电状态 | `u_ps_g[uid,t]` | 0/1 |
| $u_{i,t}^{ps,p}$ | 单机抽水状态 | `u_ps_p[uid,t]` | 0/1 |
| $R_{i,t}^{ps}$ | 向上热备用 | `R_ps_hot[uid,t]` | 万千瓦 |
| $u_{r,t}^{ps,g}$ | 分区发电方向 | `u_ps_zone_g[zone_id,t]` | 0/1 |
| $u_{r,t}^{ps,p}$ | 分区抽水方向 | `u_ps_zone_p[zone_id,t]` | 0/1 |
| $m_{i,t}^{ps}$ | 计划检修状态 | `maintenance_t[t]` | 0/1 |

## 3. 输入数据对照

| # | 输入项 | Word 定义 | JSON 字段 | Python 用法 | 判定 |
| --- | --- | --- | --- | --- | --- |
| 1 | 额定装机功率 | 发电/定速抽水额定功率 | `p_nom_wan_kw` | 发电、抽水及备用上限 | 当前定速模型对应 |
| 2 | 额定等效容量 | $E_i^{ps,rated}$ | `energy_wan_kwh` | 能量平衡和 SOC 边界 | 对应 |
| 3 | 发电效率 | $\eta_i^{ps,g}$ | `static.eta_gen` | 发电耗能和备用能量限制 | 对应 |
| 4 | 抽水效率 | $\eta_i^{ps,p}$ | `static.eta_pump` | 抽水增加储能量 | 对应 |
| 5 | SOC 上下限 | $SOC_i^{min},SOC_i^{max}$ | `static.soc_min`、`soc_max` | 时序储能量、初始储能量和备用可用能量下限 | 对应 |
| 6 | 固定运维单价 | $c_i^{ps,FOM}$ | `fom_wan_yuan_per_wan_kw_year` | 与额定装机容量相乘 | 对应 |
| 7 | 抽水模式 | 定速或变速 | `static.pump_mode` | 选择定速模型或拦截变速数据 | 对应模式分类 |
| ×8 | 变速最小抽水功率 | $P_i^{ps,p,min}$ | JSON 无字段 | `variable_speed` 时提示缺失 | 当前不支持 |
| ×9 | 变速最大抽水功率 | $P_i^{ps,p,max}$ | JSON 无字段 | `variable_speed` 时提示缺失 | 当前不支持 |
| 10 | 计划检修状态 | $m_{i,t}^{ps}$ | `timeseries.maintenance_t` | 限制发电、抽水和备用 | 字段对应，当前数据值分布需核实 |
| △11 | 初始等效储能量 | $E_i^{ps,initial}$ | JSON 无字段且当前不能提供 | 建为 `E_ps_initial` 决策变量，在 SOC 上下限内求解 | Word 参数转为变量，不新增 JSON 字段 |
| ⚠12 | 抽水持续时间 | Word 当前约束未使用独立持续时间 | `pump_duration_h` | Python 不读取 | 当前冗余字段 |

### 3.1 数据读取与校验

`DataValidator._check_storage()` 检查装机容量、能量容量和发电效率是否为空；当 `pump_mode=variable_speed` 时，明确提示需要 `pump_p_min_wan_kw` 和 `pump_p_max_wan_kw`。当前还未校验抽水效率、SOC 范围、固定运维和检修曲线长度及取值。

### 3.2 当前 JSON 数据快照

| 机组 | 功率 | 容量 | 发电/抽水效率 | SOC 范围 | 固定运维 | 抽水模式 | `maintenance_t` |
| --- | ---: | ---: | --- | --- | ---: | --- | --- |
| 琼中抽蓄 | 60 | 360 | 0.90 / 0.88 | 0.10–0.95 | 25 | `fixed_speed` | 672 个 0、8088 个 1 |

功率单位为万千瓦，容量单位为万千瓦时。当前初始及期末等效储能量由求解器在 $[360\times0.10,360\times0.95]=[36,342]$ 万千瓦时内确定。

## 4. 决策变量对照

| 变量 | Word | Python | 类型与边界 | 备注 |
| --- | --- | --- | --- | --- |
| 发电功率 | $P_{i,t}^{ps,g}$ | `P_ps_g` | 连续，非负 | 系统供电 |
| 抽水功率 | $P_{i,t}^{ps,p}$ | `P_ps_p` | 连续，非负 | 系统用电 |
| 等效储能量 | $E_{i,t}^{ps}$ | `E_ps` | 连续，非负 | 上水库能量状态 |
| 单机发电状态 | $u_{i,t}^{ps,g}$ | `u_ps_g` | 二进制 | 与抽水状态互斥 |
| 单机抽水状态 | $u_{i,t}^{ps,p}$ | `u_ps_p` | 二进制 | 与发电状态互斥 |
| 热备用 | $R_{i,t}^{ps}$ | `R_ps_hot` | 连续，非负 | 受功率、检修和能量限制 |
| 分区发电方向 | $u_{r,t}^{ps,g}$ | `u_ps_zone_g` | 二进制 | 约束分区内所有机组方向 |
| 分区抽水方向 | $u_{r,t}^{ps,p}$ | `u_ps_zone_p` | 二进制 | 约束分区内所有机组方向 |
| 初始等效储能量 | $E_i^{ps,initial}$ | `E_ps_initial` | 连续，$SOC^{min}E^{rated}\le E^{initial}\le SOC^{max}E^{rated}$ | 每台设备一个，由求解器确定 |

## 5. 运行约束对照

### 5.1 计划检修状态约束 √ / ⚠

Word 与 Python 均采用：

$$u_{i,t}^{ps,g}\le1-m_{i,t}^{ps},\qquad u_{i,t}^{ps,p}\le1-m_{i,t}^{ps}$$

Python 对应 `ps_gen_maint` 和 `ps_pump_maint`，并用 $R_{i,t}^{ps}\le P_i^{max}(1-m_{i,t}^{ps})$ 限制检修期间备用。公式对应，但当前数据中 1 的数量为 8088，需要确认 1 是否确实表示检修。

### 5.2 机组发电功率及热备用约束 √

$$0\le P_{i,t}^{ps,g}\le P_i^{ps,g,max}u_{i,t}^{ps,g}$$

$$P_{i,t}^{ps,g}+R_{i,t}^{ps}\le P_i^{ps,g,max}(1-u_{i,t}^{ps,p})$$

$$R_{i,t}^{ps}\Delta t\le\eta_i^{ps,g}\left(E_{i,t}^{ps}-SOC_i^{min}E_i^{ps,rated}\right)$$

Python 分别对应 `ps_gen_max`、`ps_hot_power` 和 `ps_hot_energy`，并额外建立检修备用上限 `ps_hot_maint`。

### 5.3 机组抽水功率约束 √ / ×

定速机组 Word 公式为：

$$P_{i,t}^{ps,p}=P_i^{ps,p,rated}u_{i,t}^{ps,p}$$

当前 `fixed_speed` 数据由 `ps_pump_fixed` 实现，与 Word 一致。

变速机组 Word 公式为：

$$P_i^{ps,p,min}u_{i,t}^{ps,p}\le P_{i,t}^{ps,p}\le P_i^{ps,p,max}u_{i,t}^{ps,p}$$

当前 JSON 缺少两个功率参数，Python 不构建该模型并主动报错。

### 5.4 单机抽发互斥约束 √

$$u_{i,t}^{ps,g}+u_{i,t}^{ps,p}\le1$$

Python 对应 `ps_mutex`。

### 5.5 分区抽发运行方向一致性约束 √

$$u_{r,t}^{ps,g}+u_{r,t}^{ps,p}\le1$$

$$u_{i,t}^{ps,g}\le u_{r,t}^{ps,g},\qquad u_{i,t}^{ps,p}\le u_{r,t}^{ps,p}$$

Python 对应 `ps_zone_mutex`、`ps_zone_gen` 和 `ps_zone_pump`。

### 5.6 储能量平衡约束 △

$$E_{i,t}^{ps}=E_{i,t-1}^{ps}+\eta_i^{ps,p}P_{i,t}^{ps,p}\Delta t-\frac{P_{i,t}^{ps,g}}{\eta_i^{ps,g}}\Delta t$$

Python 的 `ps_soc_bal` 与 Word 一致；首时段 `ps_soc_init` 以决策变量 `E_ps_initial` 代替上一时段初始储能量。

### 5.7 SOC 约束 √

$$SOC_i^{min}E_i^{ps,rated}\le E_{i,t}^{ps}\le SOC_i^{max}E_i^{ps,rated}$$

Python 对应 `ps_soc_min` 和 `ps_soc_max`。

### 5.8 初始及周期末储能量约束 △

Word 要求 $E_{i,T}^{ps}=E_i^{ps,initial}$。Python 建立相同闭环；因 JSON 不能提供初始 SOC，`E_ps_initial` 由求解器在 SOC 上下限内确定。

## 6. 系统功率平衡与备用衔接

### 6.1 分区功率平衡 √

`network.py` 使用：

$$P_{i,t}^{ps,net}=P_{i,t}^{ps,g}-P_{i,t}^{ps,p}$$

### 6.2 系统热备用衔接 △

`system.py` 已将 `R_ps_hot` 加入系统热备用汇总。抽蓄备用变量已受功率、检修和能量约束；系统热、冷备用下限合并口径与 Word 仍存在和电化学储能相同的差异。

## 7. 成本与系统目标函数对照

### 7.1 固定运行维护成本 √（当前全年算例）

$$C^{ps,FOM}=\sum_ic_i^{ps,FOM}P_i^{ps,rated}$$

Python 对每台机组计算 `fom_wan_yuan_per_wan_kw_year * p_nom_wan_kw`，与 Word 一致。当前按年度成本计取一次，未按截取时段折算。

### 7.2 目标函数组装 √

`build_storage()` 将抽蓄固定运维成本加入储能成本表达式，再由 `build_objective()` 汇入系统总目标。固定运维为常量，不影响抽蓄逐时运行决策，但影响系统总成本统计。

## 8. 当前边界处理和建模假设

- 初始 SOC 不读取 JSON，也不固定为 `soc_min`；由求解器在 `[soc_min, soc_max]` 内确定，期末恢复至同一求解值。
- 热备用能量可用性仍以 `soc_min*energy_wan_kwh` 为安全下限，不以初始储能量为下限。
- 当前只支持定速抽水；变速机组缺少最小、最大抽水功率时直接报错。
- 热备用持续时间采用一个调度时段 `dt`。
- `maintenance_t=1` 按检修停机处理。
- `pump_duration_h` 当前不进入任何公式。
- 当前以同一个 `p_nom_wan_kw` 表示发电最大功率和定速抽水额定功率。

## 9. 当前 Python 可提供的结果

| 结果 | 当前模型对应 | 类型 | 单位 |
| --- | --- | --- | --- |
| 发电功率 | `P_ps_g[(uid,t)]` | 直接变量 | 万千瓦 |
| 抽水功率 | `P_ps_p[(uid,t)]` | 直接变量 | 万千瓦 |
| 等效储能量 | `E_ps[(uid,t)]` | 直接变量 | 万千瓦时 |
| 初始等效储能量 | `E_ps_initial[(uid,)]` | 直接变量 | 万千瓦时 |
| 初始 SOC | $E_i^{ps,initial}/E_i^{ps,rated}$ | 派生 | 比例 |
| 单机抽发状态 | `u_ps_g`、`u_ps_p` | 直接变量 | 0/1 |
| 分区运行方向 | `u_ps_zone_g`、`u_ps_zone_p` | 直接变量 | 0/1 |
| 热备用 | `R_ps_hot[(uid,t)]` | 直接变量 | 万千瓦 |
| SOC | $E_{i,t}^{ps}/E_i^{rated}$ | 派生 | 比例 |
| 固定运维成本 | $c_i^{ps,FOM}P_i^{rated}$ | 派生 | 万元 |

## 10. 校验记录

- 当前 JSON：1 台定速抽水蓄能机组。
- 24 小时独立构建：193 个变量、339 条约束。
- 变量构成：6 组单机逐时变量和 2 组分区方向变量共 $8\times24=192$ 个，另有 1 个单机初始储能量变量。
- 约束构成：24 条分区方向互斥约束、13 类单机逐时约束共 312 条、1 条期末闭环约束及 2 条初始储能量边界约束，合计 339 条。
- 24 小时独立可行性求解状态：`OPTIMAL`。
- 将 `pump_mode` 改为 `variable_speed` 时，校验器提示缺少 `pump_p_min_wan_kw` 和 `pump_p_max_wan_kw`。

## 11. 当前差异与后续事项

| 优先级 | 项目 | 当前状态 | 建议 |
| --- | --- | --- | --- |
| 高 | 检修曲线语义 | 672 个 0、8088 个 1；代码把 1 解释为检修 | 优先确认数据是否反向编码，避免机组全年大部分时段被停运 |
| 高 | 变速抽水模型 | Word 有上下限公式，JSON 缺少最小、最大抽水功率 | 获取参数后再实现，当前保持明确报错 |
| 低 | 初始 SOC 口径 | Word 将其写为参数，JSON 当前不能提供，Python 将其作为有界决策变量 | 保持当前求解口径；结果输出时同时报告 `E_ps_initial` 及派生初始 SOC |
| 中 | 发电/抽水额定功率 | 当前共用 `p_nom_wan_kw` | 若两种工况额定功率不同，拆分字段 |
| 中 | 字段校验 | Validator 尚未覆盖抽水效率、SOC、检修曲线等 | 补齐必要校验，但避免增加与业务无关的过度防御 |
| 低 | `pump_duration_h` | JSON 存在但模型未使用 | 确认无业务用途后从正式数据契约删除或保留说明 |
| 低 | 短周期固定运维 | 24 小时调试仍计取年度固定成本 | 若支持短周期经济评价，明确折算规则 |

