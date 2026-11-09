# api/dependencies.py
"""依赖工厂：重资源进程内单例。"""

from typing import Optional

from api.tasks import TaskManager

_task_manager: Optional[TaskManager] = None


def get_task_manager() -> TaskManager:
    """求解任务管理器单例。"""
    global _task_manager
    if _task_manager is None:
        _task_manager = TaskManager()
    return _task_manager
