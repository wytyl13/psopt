# main.py
"""
psopt 主入口。
串联数据加载 → 校验 → 建模 → 五阶段求解 → 结果提取 → 物理校验 → 报表输出。
"""

import logging
import sys
import os

from src.data.loader import DataLoader
from src.data.validator import DataValidator
from src.core.model import Model
from src.solver.gurobi_solver import GurobiAdapter

from src.models import (
    build_objective,
    build_coal, build_gas, build_biomass, build_nuclear, build_hydro,
    build_renewable, build_csp, build_re_integrated,
    build_storage,
    build_load_and_dr, build_network, build_system_constraints,
)

from src.simulation.strategy import FiveStageStrategy
from src.simulation.trunc_strategy import TruncWindowStrategy
from src.solution.extractor import SolutionExtractor
from src.solution.validator import SolutionValidator
from src.solution.reporter import Reporter

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main():
    # ==================== 1. 数据加载与校验 ====================
    data_path = os.path.join("examples", "hainan_2030.jsonc")
    loader = DataLoader(data_path, is_local_dev=True)
    raw_data = loader.load()

    validator = DataValidator(raw_data)
    validator.validate()
    logger.info("数据校验通过。")

    # ==================== 2. 模型初始化 ====================
    solver = GurobiAdapter()
    model = Model(solver=solver)

    # ==================== 3. 逐设备建模 ====================
    cost_expressions = []

    for zone in raw_data["zones"]:
        # 3.1 各类电源
        cost_expressions.append(build_coal(model, zone, raw_data))
        cost_expressions.append(build_gas(model, zone, raw_data))
        cost_expressions.append(build_biomass(model, zone, raw_data))
        cost_expressions.append(build_nuclear(model, zone, raw_data))
        cost_expressions.append(build_hydro(model, zone, raw_data))
        cost_expressions.append(build_renewable(model, zone, raw_data))
        cost_expressions.append(build_csp(model, zone, raw_data))
        cost_expressions.append(build_re_integrated(model, zone, raw_data))
        cost_expressions.append(build_storage(model, zone, raw_data))

        # 3.2 负荷与需求响应
        cost_expressions.append(build_load_and_dr(model, zone, raw_data))

        # 3.3 分区功率平衡
        build_network(model, zone, raw_data, raw_data)

    # 3.4 系统级约束（碳排放、备用、RE 利用率）
    cost_expressions.append(build_system_constraints(model, raw_data, raw_data))  # 返回备用不足惩罚成本

    # 3.5 目标函数
    build_objective(model, cost_expressions)

    logger.info("模型构建完毕，变量数：%d", sum(len(v) if isinstance(v, dict) else 1 for v in model._vars.values()))
    
    m = model.solver.model          # gurobipy Model
    print(m.NumVars, m.NumConstrs)  # 规模
    m.write("output/model.lp")      # 导出 LP 文件，文本可读，编辑器直接打开
    
    # ==================== 4. 求解（annual 五阶段 / trunc 截断窗口）====================
    if len(sys.argv) > 1 and sys.argv[1] == "trunc":
        strategy = TruncWindowStrategy(model)
    else:
        strategy = FiveStageStrategy(
            model, total_periods=raw_data["system"]["periods"], window_size=336, step_size=168
        )
    strategy.run()

    # ==================== 5. 结果提取与校验 ====================
    extractor = SolutionExtractor(model)
    solution = extractor.extract_all()

    sol_validator = SolutionValidator(raw_data, solution)
    ok = sol_validator.run_all_checks()

    # ==================== 6. 报表输出 ====================
    reporter = Reporter(solution, raw_data)
    reporter.export_to_excel(os.path.join("output", "report_2030.xlsx"))

    if not ok:
        logger.error("物理校验未通过，请检查 output 目录与日志。")
        sys.exit(1)
    logger.info("全流程执行完毕。")


if __name__ == "__main__":
    main()
