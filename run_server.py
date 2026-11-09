#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""psopt 优化服务启动脚本。"""

import argparse
import logging

import uvicorn

if __name__ == "__main__":
    p = argparse.ArgumentParser(description="psopt 优化服务")
    p.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    p.add_argument("--port", type=int, default=8000, help="监听端口，默认 8000")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s")
    uvicorn.run("api.server.psopt_server:app", host=args.host, port=args.port)
