# 水电模型 Word—Python—JSON 对照

> 对照对象：Word《全部模型汇总-1103.docx》“径流式水电运行模型”“库容式水电运行模型”及“备用约束” / Python `src/models/hydro.py`、`src/models/system.py`、`src/models/objective.py` / JSON `examples/psopt_data_1030_已填充_标注版(1).json` 中的 `hydro.units`。
>
> 核对日期：2026-11-06。本文不再对照 MATLAB（Excel），重点说明 Word 模型、Python 实现、JSON 输入和当前求解输出之间的对应关系。

## 结论

- `hydro.py` 已实现 Word 中径流式和库容式水电的核心变量、出力边界、周期可发电量、弃水量、固定运维成本和弃水惩罚成本。
- 当前 JSON 中 4 台水电全部是库容式，均采用 `day` 调节周期；Word 正文列举的是季、月、周，`day` 是根据当前数据增加的工程扩展。
- 最小备用容量、最大备用容量已不再作为水电输入。Python 不读取这两个字段，也不建立对应约束；备用上限由预想出力和周期可发电量共同限制。
- 水电成本先由 `build_hydro()` 返回，所有电源和储能模块建模完成后，再由 `build_objective()` 汇总为系统总成本最小化目标。
- Word 要求的 6 项水电输出中，实际出力、向上旋转备用容量和弃水电量可直接输出，固定运维成本和弃水惩罚成本可准确派生；逐时弃水功率当前无法唯一输出。
- `system.py` 已把 `R_hydro` 纳入热备用汇总，但当前“热备用 + 冷备用”总量约束与 Word 的独立热备用下限并不完全等价，见“系统备用衔接”。

## 1. 符号、单位和程序对象

| Word 符号 | 含义 | Python 对象 | 单位 |
| --- | --- | --- | --- |
| $P_{i,t}^{hydro}$ | 水电机组实际有功出力 | `P_hydro[uid, t]` | 万千瓦 |
| $R_{i,t}^{hydro}$ | 库容式水电向上热备用 | `R_hydro[uid, t]` | 万千瓦 |
| $E_{i,s}^{hydro}$ | 调节周期可发电量 | `available_energy`，表达式而非决策变量 | 万千瓦时 |
| $E_{i,s}^{hydro,curt}$ | 弃水对应电量 | `E_hydro_curt_<uid>[uid, s]` | 万千瓦时 |
| $P_{i,t}^{hydro,for}$ | 强迫出力 | `forced_output_wan_kw_t[t]` | 万千瓦 |
| $P_{i,t}^{hydro,exp}$ | 预想出力 | `expected_output_wan_kw_t[t]` | 万千瓦 |
| $P_{i,t}^{hydro,avg}$ | 平均可发功率 | `avg_output_wan_kw_t[t]` | 万千瓦 |
| $\Delta t$ | 单个调度时段长度 | `system.timestep_h` | 小时 |
| $\mathcal{T}_s$ | 调节周期 $s$ 包含的时段集合 | `periods[s]` | 时段集合 |

## 2. 输入数据对照

| # | 输入项 | Word 定义 | JSON 字段 | Python 用法 | 判定 |
| --- | --- | --- | --- | --- | --- |
| 1 | 机组标识 | 机组索引 $i$ | `uid` | 作为变量和约束索引 | 对应 |
| 2 | 水电类型 | 分为径流式、库容式两套模型 | `type`：`ror` / `res` | 分支构建两类约束 | 对应 |
| 3 | 额定装机容量 | $P_i^{hydro,rated}$ | `p_nom_wan_kw` | 用于固定运维成本 | 对应；出力上限由预想出力给定，不直接用装机容量限幅 |
| 4 | 强迫出力 | $P_{i,t}^{hydro,for}$ | `timeseries.forced_output_wan_kw_t` | 构造逐时出力下限 | 对应 |
| 5 | 预想出力 | $P_{i,t}^{hydro,exp}$ | `timeseries.expected_output_wan_kw_t` | 构造逐时出力与备用的联合上限 | 对应 |
| △6 | 平均可发功率 | $P_{i,s}^{hydro,avg}$ | `timeseries.avg_output_wan_kw_t` | 对周期内逐时值积分得到可发电量 | 数据形态不同，数学含义对应 |
| ⚠7 | 调节周期 | Word 列举季、月、周 | `static.regulation_period`：`day/week/month/season` | `get_periods()` 生成 $\mathcal{T}_s$ | Python/JSON 额外支持 `day`，当前 4 台均使用 `day` |
| 8 | 固定运维单价 | $c_i^{hydro,fix}$ | `static.fom_wan_yuan_per_wan_kw_year` | 与额定容量相乘形成固定成本 | 对应 |
| 9 | 弃水惩罚单价 | $c_i^{hydro,curt}$ | `static.curtail_water_penalty_wan_yuan_per_wan_kwh` | 与弃水电量相乘形成惩罚成本 | 对应，仅库容式使用 |
| △10 | 是否提供热备用 | Word 默认库容式可提供向上备用 | `static.can_provide_hot_reserve` | `false` 时增加 $R_{i,t}^{hydro}=0$ | 工程开关；比 Word 多一层机组能力筛选 |
| 11 | 调度时段数 | 调度集合 $t$ | `system.periods` | 决定变量和逐时约束规模 | 对应 |
| 12 | 时段长度 | $\Delta t$ | `system.timestep_h` | 功率折算电量 | 对应 |
| △13 | 日历年份 | 用于确定调节周期边界 | `system.year` | 生成日、周、月、季的时段集合 | Python 辅助输入 |
| 14 | 最小/最大备用容量 | 当前业务不再纳入 | JSON 中无字段 | Python 不读取、不建约束 | 符合当前口径，不属于遗漏 |

### 2.1 月度曲线预处理

当前 JSON 的强迫出力、平均出力和预想出力均以 12 个月度值输入。`DataLoader._expand_monthly_hydro()` 按每月实际小时数展开到 8760 点，同一个月内各小时使用该月数值。`DataValidator._check_hydro()` 随后校验三条曲线均为非负且长度等于 `system.periods`。

### 2.2 当前 JSON 水电数据快照

| 分区 | 机组 | 类型 | 装机容量（万千瓦） | 固定运维 | 调节周期 | 弃水惩罚 | 可提供热备用 | 强迫出力范围 | 平均出力范围 | 预想出力范围 |
| --- | --- | --- | ---: | ---: | --- | ---: | --- | --- | --- | --- |
| 海南分区 | 戈枕 | `res` | 8.2 | 20 | `day` | 0.3 | 是 | 0–0 | 0.2–4.1 | 4.8–7.6 |
| 海南分区 | 海南小水电 | `res` | 46.0 | 25 | `day` | 0.3 | 否 | 2.8–14.8 | 8.9–26.4 | 18.1–35.8 |
| 海南分区 | 牛路岭 | `res` | 9.2 | 25 | `day` | 0.3 | 否 | 0.3–0.3 | 0.5–3.6 | 4.4–5.8 |
| 海南分区 | 大广坝 | `res` | 24.2 | 25 | `day` | 0.3 | 否 | 0–0 | 0.6–12.3 | 14.4–22.8 |

> 表中出力范围来自月度值展开后的 8760 小时曲线，单位均为万千瓦。固定运维单位为万元/（万千瓦·年），弃水惩罚单位为万元/万千瓦时。

## 3. 决策变量对照

| 变量 | Word | Python | 备注 |
| --- | --- | --- | --- |
| 实际有功出力 | $P_{i,t}^{hydro}$ | `P_hydro`，索引 `(uid, t)`，连续且非负 | 径流式、库容式共用变量组 |
| 向上热备用 | $R_{i,t}^{hydro}$ | `R_hydro`，索引 `(uid, t)`，连续且非负 | 径流式及禁用备用的库容式机组通过等式固定为 0 |
| 弃水对应电量 | $E_{i,s}^{hydro,curt}$ | `E_hydro_curt_<uid>`，索引 `(uid, s)`，连续且非负 | 每台库容式机组单独建立变量组 |
| 周期可发电量 | $E_{i,s}^{hydro}$ | 不建变量，直接计算 `available_energy` | 输入参数形成的常量表达式 |

## 4. 约束对照

> 判定标记：`√` 表示 Python 与 Word 约束一致或数学等价；`×` 表示当前实现与 Word 不等价，需要整改。`△` 和 `⚠` 仅标记差异性质，并统一放在序号前。

### 4.1 径流式水电运行约束 √

Word“径流式水电运行模型—运行约束”：

$$P_{i,t}^{hydro,for} \le P_{i,t}^{hydro} \le P_{i,t}^{hydro,exp}$$

Python 将双边约束拆成 `hydro_ror_pmin_<uid>_<t>` 和 `hydro_ror_pmax_<uid>_<t>` 两条。由于 Word 未给径流式水电设置备用变量，共用的备用变量另由工程约束固定：

$$R_{i,t}^{hydro}=0$$

### 4.2 库容式水电出力上下限约束 √

Word“库容式水电运行模型—（1）出力上下限约束”：

$$P_{i,t}^{hydro,for} \le P_{i,t}^{hydro}$$

$$P_{i,t}^{hydro}+R_{i,t}^{hydro} \le P_{i,t}^{hydro,exp}$$

$$R_{i,t}^{hydro} \ge 0$$

Python 对应约束族为 `hydro_res_pmin_<uid>_<t>`、`hydro_res_pmax_<uid>_<t>`；$R\ge0$ 由变量下界实现。当 `can_provide_hot_reserve=false` 时，再增加：

$$R_{i,t}^{hydro}=0$$

因此不需要单独输入“最大备用容量”：逐时备用自然满足 $R_{i,t}^{hydro}\le P_{i,t}^{hydro,exp}-P_{i,t}^{hydro}$，并继续受周期水能约束限制。

### 4.3 周期可发电量定义 √

Word“（2）周期可发电量约束”先定义：

$$E_{i,s}^{hydro}=P_{i,s}^{hydro,avg}\,H_s\,\Delta t$$

当前 JSON 将平均出力按月输入后展开为逐时曲线，因此 Python 使用更一般的离散积分形式：

$$E_{i,s}^{hydro}=\sum_{t\in\mathcal{T}_s}P_{i,t}^{hydro,avg}\,\Delta t$$

当周期内平均出力为常数时，两种写法完全相同；周期跨月时，Python 会按各小时所属月份加权计算。

### 4.4 周期可发电量与弃水平衡 √

Word 的周期能量上限为：

$$\sum_{t\in\mathcal{T}_s}\left(P_{i,t}^{hydro}+R_{i,t}^{hydro}\right)\Delta t\le E_{i,s}^{hydro}$$

Word“弃水量及弃水惩罚”定义：

$$E_{i,s}^{hydro,curt}=E_{i,s}^{hydro}-\sum_{t\in\mathcal{T}_s}\left(P_{i,t}^{hydro}+R_{i,t}^{hydro}\right)\Delta t$$

$$E_{i,s}^{hydro,curt}\ge0$$

Python 将上面三式合并成一个等价的水能平衡等式 `hydro_res_balance_<uid>_<s>`：

$$\sum_{t\in\mathcal{T}_s}\left(P_{i,t}^{hydro}+R_{i,t}^{hydro}\right)\Delta t+E_{i,s}^{hydro,curt}=\sum_{t\in\mathcal{T}_s}P_{i,t}^{hydro,avg}\Delta t$$

弃水非负性由 `E_hydro_curt_<uid>` 的变量下界实现。该等式与 Word 的“能量不等式 + 弃水定义 + 弃水非负”完全等价。

## 5. 系统备用衔接 ×

Word 2.2.7.4 “备用约束—（3）系统热备用容量约束”把库容式水电与煤电、燃气、抽水蓄能、电化学储能共同计入系统热备用：

$$R_{p,t}^{hot}=\sum_iR_{i,t}^{coal}+\sum_iR_{i,t}^{gas}+\sum_iR_{i,t}^{hydro}+\sum_iR_{i,t}^{ps}+\sum_iR_{i,t}^{bat}$$

`system.py` 已读取 `R_hydro` 并逐台加入 `hot_res_expr`，所以水电备用已经接入系统级约束；不具备能力的机组因 $R=0$ 不会贡献备用。

当前系统约束写法为：

$$R_{p,t}^{hot}+R_{p,t}^{cold}\ge R_{p,w}^{hot,req}+R_{p,w}^{cold,req}$$

$$R_{p,t}^{cold}\ge R_{p,w}^{cold,req}$$

而 Word 对热备用和冷备用分别设置独立下限。当前写法允许“超过最低要求的冷备用”补足热备用缺口，因此与 Word 并不完全等价。水电备用变量的接入已经完成，但系统级备用公式后续应单独整改为热、冷备用各自满足下限。

## 6. 成本与系统目标函数对照 √

> 判定标记与约束对照相同：`√` 表示当前 Python 实现与 Word 一致或数学等价；`×` 表示不一致，需要整改。

### 6.1 固定运行维护成本 √（当前全年算例）

Word 对径流式和库容式水电均按额定装机容量计算固定运行维护成本：

$$C_{hydro}^{fix}=\sum_i c_i^{hydro,fix}P_i^{hydro,rated}$$

Python 在每台机组循环中计算：

```python
fom = st.get("fom_wan_yuan_per_wan_kw_year", 0.0) * p_nom
```

当前算例为全年 8760 小时，按年固定运维单价直接计入是匹配的；如果以后运行短周期算例，是否按 $T/8760$ 折算需要另行确定业务口径。

### 6.2 弃水惩罚成本 √

Word“弃水量及弃水惩罚”：

$$C_{hydro}^{curt}=\sum_i\sum_s c_i^{hydro,curt}E_{i,s}^{hydro,curt}$$

Python 对每个库容式机组、每个调节周期累加 `E_curt[uid, s] * curtail_penalty`，与 Word 一致。

### 6.3 目标函数组装顺序 √

`build_hydro()` 只负责建立水电变量、约束并返回：

$$C_{hydro}=C_{hydro}^{fix}+C_{hydro}^{curt}$$

`main.py` 依次收集煤电、燃气、生物质、核电、水电、新能源、储能和负荷侧等模块返回的成本表达式，最后由 `build_objective()` 一次性设置系统总成本最小化目标。因此，水电模块不是独立求解，而是参与全系统联合优化。

## 7. 输出结果对照

> 判定口径：模型中存在对应决策变量的，属于“直接输出”；没有独立变量但能由输入或求解变量准确计算的，属于“派生输出”，仍判定为 `√`；当前模型既无对应变量、也不能唯一推导的，判定为 `×`。

| # | Word 输出 | 当前模型对应 | 结果 | 理解 |
| --- | --- | --- | --- | --- |
| 1 | 库容式水电实际出力 | `P_hydro[(uid, t)]` | √ | 直接决策变量，可按库容式机组 `uid` 提取逐时结果 |
| 2 | 向上旋转备用容量 | `R_hydro[(uid, t)]` | √ | 直接决策变量；不具备备用能力的机组结果固定为 0 |
| 3 | 弃水电量 | `E_hydro_curt_<uid>[(uid, s)]` | √ | 直接决策变量，按机组和调节周期输出 |
| ⚠4 | 弃水功率 | 当前无对应变量 | × | 只有周期弃水电量，不能唯一还原逐时弃水功率 |
| △5 | 固定运维成本 | $\sum_i c_i^{hydro,fix}P_i^{hydro,rated}$ | √ | 可由 JSON 静态参数准确计算 |
| △6 | 弃水惩罚成本 | $\sum_i\sum_s c_i^{hydro,curt}E_{i,s}^{hydro,curt}$ | √ | 可由弃水变量和弃水惩罚单价准确计算 |

当前库容式模型只约束整个调节周期的水能平衡，并允许水能在周期内跨时段调节，因此不能直接定义：

$$P_{i,t}^{hydro,curt}=P_{i,t}^{hydro,avg}-P_{i,t}^{hydro}-R_{i,t}^{hydro}$$

某个时段的实际出力可能高于该时段平均可发功率，差额来自调节周期内的水库调节。若要输出具有确定物理含义的逐时弃水功率，需要增加逐时水量平衡，或明确将周期弃水电量分摊到各时段的规则。

输出时还需进行单位转换：

- Python 功率单位为万千瓦，Word 输出单位为 MW，数值乘以 10。
- Python 电量单位为万千瓦时，Word 输出单位为 MWh，数值乘以 10。
- Python 成本单位为万元，Word 输出单位为元，数值乘以 10,000。

## 8. 校验记录

- 当前 JSON：2030 年、8760 小时、1 小时时间步长，4 台库容式水电，均为日调节。
- 全年单独构建水电模块时，变量数为 71,540：`P_hydro` 35,040、`R_hydro` 35,040、日弃水变量 1,460。
- 全年水电约束数为 97,820：出力下限 35,040、出力与备用联合上限 35,040、3 台禁用备用机组的 $R=0$ 约束 26,280、日水能平衡 1,460。
- 24 小时截面构建结果：196 个变量、268 条约束，数量与上述构成一致。
- `tests/models/test_hydro.py` 覆盖了日周期水能平衡和 `can_provide_hot_reserve=false` 时备用固定为零两项核心行为；2026-11-06 实测 `2 passed`。

## 9. 当前差异与后续事项

| 优先级 | 项目 | 当前状态 | 建议 |
| --- | --- | --- | --- |
| 高 | 系统热备用下限 | `system.py` 允许额外冷备用替代部分热备用，与 Word 不完全一致 | 后续将热备用、冷备用分别建立独立下限 |
| 中 | 逐时弃水功率 | 当前仅有周期弃水电量，无法唯一得到逐时弃水功率 | 若 Word 坚持要求该输出，增加逐时水量平衡或明确周期弃水分摊规则 |
| 低 | 调节周期口径 | Word 列举季/月/周，当前数据使用日 | 若日调节为正式需求，在 Word 中补充“日” |
| 低 | 短周期固定运维 | 当前全年算例无问题 | 若支持短周期独立求解，明确是否按仿真时长折算年固定成本 |

