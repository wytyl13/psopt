#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
@Time    : 2026/10/29 13:46
@Author  : weiyutao
@File    : test.py
"""

from src.core.expr import Expr

import gurobipy as gp

m = gp.Model()
x = m.addVar();
y = m.addVar()

e1 = Expr(x) + Expr(y)
print(type(e1._solver_object).__name__)

e2 = Expr(0) + Expr(1)
print(type(e2._solver_object).__name__)
