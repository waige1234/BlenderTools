"""短序列的结构预检和已交付帧核对。不切帧，不创建目录。"""

from copy import deepcopy
import os
from pathlib import Path
import re

from . import _compositor_paths as paths, _still
from ._core import QueryError, checked
from ._plans import _validate_uid, digest
from ._queries import _invalid, _ref
from ._shaders import _text


MAX_FRAMES = 32


def _names(frames, names):
    if type(frames) not in (tuple, list) or not 1 <= len(frames) <= MAX_FRAMES:
        _invalid("frames", "需要 1 至 32 个帧号")
    if any(type(n) is not int or not 0 <= n <= 1048574 for n in frames):
        _invalid("frames", "需要非负整数帧")
    if len(set(frames)) != len(frames):
        _invalid("frames", "帧号不能重复")
    if names is None:
        names = [f"frame_{n:06d}" for n in frames]
    if type(names) not in (tuple, list) or len(names) != len(frames):
        _invalid("names", "须为与帧一一对应的目录名列表")
    for name in names:
        _text("names", name)
        if not paths._plain(name) or name in {".", ".."}:
            _invalid("names", "只接受单层普通目录名")
    if len({name.casefold() for name in names}) != len(names):
        raise QueryError("DUPLICATE_OUTPUT", "多个帧指向同名目录")
    return list(names)


def _hash(value):
    return type(value) is str and re.fullmatch("[a-f0-9]{64}", value)


def _receipt(resume, frames):
    if resume is None:
        return
    if (type(resume) is not dict or set(resume) != {"source", "completed"} or not _hash(resume["source"])
            or type(resume["completed"]) is not dict or not set(resume["completed"]) <= set(map(str, frames))):
        _invalid("resume", "需要同一序列的完整 resume 回执")
    for row in resume["completed"].values():
        if type(row) is not dict or set(row) != {"state", "files"} or not all(map(_hash, row.values())):
            _invalid("resume", "已完成帧记录格式有误")


def markers(scene):
    mapping = {}
    for m in checked(scene.timeline_markers):
        if m.camera is None:
            continue
        if m.frame in mapping:
            raise QueryError("AMBIGUOUS_CAMERA", "同帧有多个相机标记", frame=m.frame)
        mapping[m.frame] = dict(frame=m.frame, name=m.name, camera=_ref(m.camera))
    return [mapping[n] for n in sorted(mapping)]


def _marker(bindings, frame):
    # Blender 在最早的绑定之前也选用首个有相机的标记。
    return next((m for m in reversed(bindings) if m["frame"] <= frame), bindings[0] if bindings else None)


def status(row, proof):
    folder = Path(row["directory"])
    if not os.path.lexists(folder):
        return "MISSING"
    if not proof:
        return "OCCUPIED"
    try:
        stamp = paths.identity(folder)
        expected = list(row["formats"])
        layout = dict(directory=str(folder), parent=row["parent"], filenames=expected)
        paths.verify(layout, stamp)
        if any(not (folder/name).is_file() for name in expected):
            return "PARTIAL"
        actual = _still.files.verify(layout, stamp, expected, row["size"])
        return "COMPLETE" if digest(actual) == proof["files"] else "CHANGED"
    except QueryError as error:
        if error.code == "TIMEOUT":
            raise
    except OSError:
        pass
    return "CHANGED"


def source_key(bpy, args, base, bindings, parent):
    # 默认仅同进程。跨进程还要求调用方提供同一来源版本且配置及数据身份匹配。
    guard = _still.trees._guard(base["originals"], session=False) if args["source_id"] else base["guard"]
    return digest((bpy.app.build_hash.decode(), {k: v for k, v in args.items() if k != "resume"},
                   base["scope"], guard, bindings, parent))


def inspect_sequence(args):
    root = Path(args["output_dir"])
    first = dict(scene_uid=args["scene_uid"], output_dir=str(root/args["names"][0]))
    base, bpy, scene, graph = _still._inspect(first, allow_existing=True)
    bindings = markers(scene)
    cameras = {o.session_uid for o in checked(scene.objects) if o.type == "CAMERA" and o.data and not o.data.is_missing}
    parent = base["output"]["parent"]
    key = source_key(bpy, args, base, bindings, parent)
    receipt = args["resume"]
    if receipt and receipt["source"] != key:
        raise QueryError("SOURCE_CHANGED", "场景、来源版本、相机标记或序列参数与上次不符")
    blockers = list(base["blockers"])
    rows = []
    for frame, name in checked(zip(args["frames"], args["names"])):
        directory = str(root/name)
        layout = paths.layout(bpy, scene, graph, directory, frame=frame, allow_existing=True)
        formats = _still._expected(graph, layout, base["compositing"], scene.render.image_settings)
        marker = _marker(bindings, frame)
        camera = marker["camera"] if marker else base["camera"]
        if camera["uid"] not in cameras:
            raise QueryError("NO_RENDER_SOURCE", "绑定相机不在当前场景或数据缺失", frame=frame)
        row = dict(frame=frame, camera=camera, marker=marker, directory=directory, parent=parent,
                   size=base["size"], formats=formats)
        proof = receipt["completed"].get(str(frame)) if receipt else None
        row["status"] = status(row, proof)
        if row["status"] not in ("MISSING", "COMPLETE"):
            blockers.append(row["status"])
        rows.append(row)
    if sum(len(row["formats"]) for row in rows) > 512:
        blockers.append("OUTPUT_LIMIT")
    if len(rows)*base["size"][0]*base["size"][1]*len(base["formats"]) > 256_000_000:
        blockers.append("PIXEL_BUDGET")
    return dict(args=args, source=key, ready=not blockers, blockers=sorted(set(blockers)), items=rows,
                missing=[r["frame"] for r in rows if r["status"] == "MISSING"],
                complete=[r["frame"] for r in rows if r["status"] == "COMPLETE"],
                original=dict(frame=base["frame"], camera=base["camera"], guard=base["guard"],
                              scope=base["scope"], originals=base["originals"], tree_uid=base["tree_uid"]),
                markers=bindings, source_risks=base["source_risks"])


def plan_render_sequence(*, scene_uid, output_dir, frames, names=None, source_id=None, resume=None):
    """短序列只读预检。frames 为 1 至 32 个不重复的非负整帧。output_dir 为已有绝对父目录。

    每帧独立子目录，默认 frame_000001，可用 names 逐帧指定。按相机标记预测，不切帧。
    COMPLETE 只认 resume 中已核实的帧。仅 MISSING 可补渲，部分、占用或内容改变均阻止执行。
    默认限同进程。跨进程须首次就提供稳定的 source_id 作为调用方确认的场景与依赖版本。
    """
    _validate_uid("scene_uid", scene_uid)
    _text("output_dir", output_dir)
    if source_id is not None:
        _text("source_id", source_id)
        if not source_id.strip():
            _invalid("source_id", "不能为空白")
    names = _names(frames, names)
    _receipt(resume, frames)
    args = dict(scene_uid=scene_uid, output_dir=output_dir, frames=list(frames),
                names=names, source_id=source_id, resume=deepcopy(resume))
    return lambda: inspect_sequence(args)
