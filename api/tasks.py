# api/tasks.py
"""
求解任务管理：内存任务表 + 后台线程执行。
全局锁串行求解（一次一个）；服务重启任务丢失，无持久化。
"""

import json
import logging
import os
import threading
import traceback
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.loader import DataLoader
from src.run import _MODE_LABELS, run_provinces

logger = logging.getLogger(__name__)


def _default_result(path: str) -> Optional[Dict[str, str]]:
    """按输入文件第一个对象的 system.name 到 default_result/ 找已算好的结果（<system.name>_result_消纳.json、<system.name>_result_保供.json）。
    对方传的文件名固定是 input.json，按文件名区分不了，所以按 system.name 找。

    Args:
        path (str): 多省输入文件路径。

    Returns:
        dict[str, str] | None: 两种模式的结果都在时返回 {消纳: 绝对路径, 保供: 绝对路径}；都不在返回 None（照常求解）。

    Raises:
        ValueError: 只在一种（默认结果不全，不求解）。
    """
    try:  # 读不了、不是数组、没有 system.name：返回 None 照常求解，原因由后面的求解报出
        with open(path, encoding="utf-8") as f:
            name = json.loads(DataLoader(path)._strip_comments(f.read()))[0]["system"]["name"]
    except Exception:
        return None
    files = {label: Path("default_result") / f"{name}_result_{label}.json" for label in _MODE_LABELS.values()}
    found = [k for k, f in files.items() if f.is_file()]
    if len(found) == 1:
        missing = next(k for k in files if k not in found)
        raise ValueError(f"默认结果不全，default_result 里缺少 {files[missing].name}")
    if not found:
        return None
    return {k: Path(os.path.abspath(f)).as_posix() for k, f in files.items()}  # 绝对路径、分隔符 /，同 run_provinces


class TaskManager:
    """内存任务注册表。"""

    def __init__(self):
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._guard = threading.Lock()  # 任务表读写锁
        # ponytail: 全局锁一次只跑一个求解（license 与内存所限），要并发再改任务队列+并发上限
        # 公开命名：检修规划同步接口（maint_router）与后台任务共用此锁串行
        self.solve_lock = threading.Lock()

    def submit(self, path: str, params: Dict[str, Any], huji_flag: bool = False) -> str:
        """登记任务并起后台线程求解（一个任务固定算消纳、保供两种模式）。

        Args:
            path (str): 多省输入文件路径（数组 [{省}, …]）。
            params (dict): 求解参数（只含显式传入项）。
            huji_flag (bool): 可不传，默认 False。省间互济通道的一端不在 zones 里时，False 不报错、这条通道不建模，
                True 报错（同 run_provinces）。

        Returns:
            str: task_id。
        """
        task_id = uuid.uuid4().hex[:12]
        with self._guard:
            self._tasks[task_id] = {"status": "PENDING", "progress": 0,
                                    "detailed_status": "排队中", "error_message": None,
                                    "result": None}
        threading.Thread(target=self._run, args=(task_id, path, params, huji_flag),
                         name=f"psopt-{task_id}", daemon=True).start()
        return task_id

    def _run(self, task_id: str, path: str, params: Dict[str, Any], huji_flag: bool) -> None:
        """后台线程：拿全局锁 → 求解（消纳、保供各算一遍，结果各写到输入文件旁）→ 回写状态，result 存 {消纳: 路径, 保供: 路径}；
        两种都算完才是 SUCCESS；某种模式算到一半出错时原因前面带「消纳：」或「保供：」（先算完的那份文件已写在磁盘上）；
        default_result/ 里已有这个输入文件的两份结果时不求解，直接 SUCCESS、result 存两份默认结果的路径；
        只有一份时 FAILED。异常记日志，不外抛。"""
        task = self._tasks[task_id]
        label = None  # 正在算的模式在结果里的键（消纳 / 保供）；还没开始算时是 None

        def on_mode(x: str) -> None:
            """某种模式开始算：状态文字带上模式（求解中（消纳） / 求解中（保供））。"""
            nonlocal label
            label = x
            task.update(detailed_status=f"求解中（{x}）")

        try:
            result = _default_result(path)  # 默认结果：都在直接成功，只有一份报错，都没有照常求解；不占求解锁
            if result is not None:
                task.update(status="SUCCESS", progress=100, detailed_status="完成", result=result)
                logger.info("[psopt]-%s- 取默认结果，不求解", task_id)
                return
            os.makedirs("output", exist_ok=True)
            log_file = f"output/solve_{task_id}.log"
            with self.solve_lock:
                task.update(status="RUNNING", progress=50, detailed_status="求解中")
                result = run_provinces(path, log_file=log_file, on_mode=on_mode, huji_flag=huji_flag, **params)
            task.update(status="SUCCESS", progress=100, detailed_status="完成", result=result)
            logger.info("[psopt]-%s- 求解完成", task_id)
        except Exception as e:
            # 某种模式算到一半出错：原因前面带上是哪种模式
            task.update(status="FAILED", detailed_status="失败",
                        error_message=f"{label}：{e}" if label else str(e))
            logger.error("[psopt]-%s- 求解失败: %s\n%s", task_id, task["error_message"], traceback.format_exc())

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
