"""不依赖 Blender 的错误与协作式时限。"""

from contextlib import contextmanager
from contextvars import ContextVar
from math import isfinite
from time import get_clock_info, monotonic


# 部分 Windows Python 的 monotonic 只有毫秒级精度。优先使用更精细的单调计时器。
_clock = get_clock_info("monotonic")
_performance = get_clock_info("perf_counter")
if _performance.monotonic and _performance.resolution < _clock.resolution:
    from time import perf_counter as monotonic
    _clock = _performance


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
    # 小于一次可分辨刻度的预算在首次检查时到期，不依赖系统启动时长造成的浮点舍入。
    now = monotonic()
    end = now if seconds < _clock.resolution else now + seconds
    outer = _deadline.get()
    token = _deadline.set(end if outer is None else min(end, outer))
    try:
        yield
    finally:
        _deadline.reset(token)
