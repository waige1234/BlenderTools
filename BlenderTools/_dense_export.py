"""临时提高输出帧率并反向映射求值时间。原动作、条带和形态通道始终保留。"""

from contextlib import contextmanager
from math import isclose, isfinite

from ._core import QueryError, check_time, recovery_scope


_FIELDS = ("fps", "fps_base", "frame_map_old", "frame_map_new")
MIN_BASE = 9.999999747378752e-6  # RNA 单精度的 1e-5


def _base(fmt, original):
    # 本机 glTF 采样器用 frame / (fps * fps_base) 写秒数。其他导出器按有效帧率。
    return 1. / original if fmt in ("GLTF", "GLB") else original


def dense_blockers(scene, plan):
    """按 Blender 5.1 的 RNA 范围预检，避免赋值时被静默截断。"""
    if "subdivisions" not in plan:
        return []
    count = plan["subdivisions"]
    if type(count) is not int or count not in (1, 2, 4, 8):
        return ["INVALID_SUBDIVISIONS"]
    render = scene.render
    reasons = []
    if render.frame_map_old != render.frame_map_new:
        reasons.append("TIME_REMAP")
    if (not 1 <= render.fps*count <= 32767 or not isfinite(render.fps_base) or render.fps_base <= 0
            or not MIN_BASE <= _base(plan["format"], render.fps_base) <= 1e6):
        reasons.append("DENSE_RATE")
    if any(clip["end"]*count > 1048574 for clip in plan["clips"]):
        reasons.append("DENSE_RANGE")
    return reasons


def _values(render):
    return {k: getattr(render, k) for k in _FIELDS}


@contextmanager
def dense_clock(bpy, scene, layer, rig, mesh, plan):
    """外层负责片段范围和帧恢复。场景映射同时驱动骨架、NLA 和形态，无需改写绑定。"""
    if "subdivisions" not in plan:
        yield 1
        return
    blockers = dense_blockers(scene, plan)
    if blockers:
        raise QueryError("PLAN_BLOCKED", "加密采样的帧号或帧率无效", blockers=blockers)
    count = plan["subdivisions"]
    render = scene.render
    original = _values(render)
    desired = dict(original, fps=original["fps"]*count, fps_base=_base(plan["format"], original["fps_base"]))
    if count != 1:
        desired.update(frame_map_old=1, frame_map_new=count)
    expected = original
    try:
        # 先设速率，再设求值映射。输出帧 k 实际求值于原场景 k / count。
        for name, value in desired.items():
            check_time()
            if expected[name] != value:
                setattr(render, name, value)
                expected = _values(render)
        if any(not isclose(expected[k], v, rel_tol=1e-7) for k, v in desired.items()):
            raise QueryError("DENSE_RATE", "帧率或求值时间映射未按计划生效")
        yield count
    finally:
        with recovery_scope():
            if bpy.context.scene != scene or bpy.context.view_layer != layer:
                raise QueryError("RESTORE_CONFLICT", "加密导出期间活动场景或视图层已切换")
            observed = _values(render)
            conflicts = [k for k in _FIELDS if observed[k] != expected[k]]
            for name, value in original.items():
                if name in conflicts:
                    continue
                if getattr(render, name) != value:
                    try:
                        setattr(render, name, value)
                    except (AttributeError, TypeError, ValueError, RuntimeError):
                        conflicts.append(name)
            actual = _values(render)
            if conflicts or actual != original:
                fields = sorted(set(conflicts) | {k for k in original if actual[k] != original[k]})
                raise QueryError("RESTORE_CONFLICT", "加密导出期间的时间设置发生外部变化或未恢复", fields=fields)
