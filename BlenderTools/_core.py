"""不依赖 Blender 的错误与协作式时限。"""

from contextlib import contextmanager
from contextvars import ContextVar
from math import isfinite
from time import monotonic


class QueryError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


_deadline = ContextVar("blender_tools_deadline", default=None)


def check_time():
    end = _deadline.get()
    if end is not None and monotonic() >= end:
        raise QueryError("TIMEOUT", "查询已超过时限，未继续执行。")


def checked(items):
    for item in items:
        check_time()
        yield item


@contextmanager
def recovery_scope():
    """一旦开始补偿，原查询的截止时间不能把恢复截断。"""
    token = _deadline.set(None)
    try:
        yield
    finally:
        _deadline.reset(token)


@contextmanager
def time_budget(seconds):
    if (type(seconds) not in (int, float) or not 0 < seconds <= 3600
            or not isfinite(seconds)):
        raise QueryError("INVALID_ARGUMENT", "timeout 必须是大于 0 且不超过 3600 的秒数。")
    end = monotonic() + seconds
    outer = _deadline.get()
    token = _deadline.set(end if outer is None else min(end, outer))
    try:
        yield
    finally:
        _deadline.reset(token)
