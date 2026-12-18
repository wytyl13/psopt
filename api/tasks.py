# api/tasks.py
"""
求解任务管理：内存任务表 + 后台线程执行。
全局锁串行求解（一次一个）；服务重启任务丢失，无持久化。
"""

import logging
import os
import threading
import traceback
import uuid
from typing import Any, Dict, List, Optional

from src.run import run_provinces

logger = logging.getLogger(__name__)


class TaskManager:
    """内存任务注册表。"""

    def __init__(self):
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._guard = threading.Lock()  # 任务表读写锁
        # ponytail: 全局锁一次只跑一个求解（license 与内存所限），要并发再改任务队列+并发上限
        # 公开命名：检修规划同步接口（maint_router）与后台任务共用此锁串行
        self.solve_lock = threading.Lock()

    def submit(self, path: str, params: Dict[str, Any]) -> str:
        """登记任务并起后台线程求解。

        Args:
            path (str): 多省输入文件路径（数组 [{省}, …]）。
            params (dict): 求解参数（只含显式传入项）。

        Returns:
            str: task_id。
        """
        task_id = uuid.uuid4().hex[:12]
        with self._guard:
            self._tasks[task_id] = {"status": "PENDING", "progress": 0,
                                    "detailed_status": "排队中", "error_message": None,
                                    "result": None}
        threading.Thread(target=self._run, args=(task_id, path, params),
                         name=f"psopt-{task_id}", daemon=True).start()
        return task_id

    def _run(self, task_id: str, path: str, params: Dict[str, Any]) -> None:
        """后台线程：拿全局锁 → 求解（结果写到输入文件旁）→ 回写状态，result 存结果文件路径；异常记日志，不外抛。"""
        task = self._tasks[task_id]
        try:
            os.makedirs("output", exist_ok=True)
            log_file = f"output/solve_{task_id}.log"
            with self.solve_lock:
                task.update(status="RUNNING", progress=50, detailed_status="求解中")
                result = run_provinces(path, log_file=log_file, **params)
            task.update(status="SUCCESS", progress=100, detailed_status="完成", result=result)
            logger.info("[psopt]-%s- 求解完成", task_id)
        except Exception as e:
            task.update(status="FAILED", detailed_status="失败", error_message=str(e))
            logger.error("[psopt]-%s- 求解失败: %s\n%s", task_id, e, traceback.format_exc())

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        """取任务记录；不存在返回 None。"""
        with self._guard:
            return self._tasks.get(task_id)

    def list_all(self) -> List[Dict[str, Any]]:
        """全部任务的状态概览，按创建顺序，不含结果。"""
        keys = ("status", "progress", "detailed_status", "error_message")
        with self._guard:
            return [{"task_id": tid, **{k: task[k] for k in keys}}
                    for tid, task in self._tasks.items()]
