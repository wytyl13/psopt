# api/response.py
"""统一响应包装 {"success, message, data, timestamp"}。"""

from datetime import datetime
from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


def make_response(success: bool, message: str, data: Any = None,
                  status_code: int = 200) -> JSONResponse:
    """统一包装响应体。

    Args:
        success (bool): 是否成功。
        message (str): 给用户直接看的信息。
        data (Any): 结果数据，经 jsonable_encoder 序列化。
        status_code (int): HTTP 状态码。

    Returns:
        JSONResponse: 统一结构响应。
    """
    return JSONResponse(status_code=status_code, content={
        "success": success, "message": message,
        "data": jsonable_encoder(data),
        "timestamp": datetime.now().isoformat(),
    })
