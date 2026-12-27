"""静帧合成输出的目录预留、名称约束和恢复检查。"""

import os
from pathlib import Path
import re
import stat

from ._compositor_outputs import _item_name
from ._core import QueryError, checked


def _require(ok):
    if not ok:
        raise QueryError("UNSAFE_OUTPUT", "需要现有本地父目录下未占用、无模板或重定向的独立目录和普通 PNG 名称")


def _plain(name):
    return (bool(name) and not re.search(r'[\x00-\x1f<>:"/\\|?*#{}]', name)
            and name == name.strip() and not name.endswith("."))


def identity(path):
    info = path.lstat()
    _require(stat.S_ISDIR(info.st_mode) and (info.st_ino or path == path.parent) and
             not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return [info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None)]


def destination(raw, *, allow_existing=False):
    folder = Path(raw)
    reserved = os.path.isreserved(folder) if hasattr(os.path, "isreserved") else folder.is_reserved()
    _require(folder.is_absolute() and not raw.startswith(("//", "\\\\")) and folder.name
             and all(_plain(p) for p in folder.parts[1:]) and not reserved)
    try:
        for parent in folder.parents:
            identity(parent)
        _require((allow_existing or not os.path.lexists(folder)) and folder.resolve() == folder)
        return folder, identity(folder.parent)
    except (OSError, ValueError) as error:
        raise QueryError("UNSAFE_OUTPUT", "无法核准输出父目录") from error


def _separate(bpy, raw, folder):
    if raw and (bpy.data.filepath or not raw.startswith("//")):
        path = Path(bpy.path.abspath(raw))
        if path.is_absolute():
            _require(not path.resolve().is_relative_to(folder))


def layout(bpy, scene, graph, raw, *, frame=None, allow_existing=False):
    render = scene.render
    folder, parent = destination(raw, allow_existing=allow_existing)
    frame = scene.frame_current if frame is None else frame
    _require(render.image_settings.file_format == "PNG" and not render.use_multiview and frame >= 0)
    _separate(bpy, render.filepath, folder)
    targets = ["main.png"]
    branches = []
    for (path, name), node in checked(graph.nodes.items()):
        if node.type != "OUTPUT_FILE":
            continue
        _separate(bpy, node.directory, folder)
        prefix = f"branch_{len(branches)+1:03d}_####_"
        _require(node.format.media_type == "IMAGE" and len(node.file_output_items) > 0)
        for item in checked(node.file_output_items):
            fmt = item.format if item.override_node_format else node.format
            _require(fmt.file_format == "PNG" and _plain(item.name))
            targets.append(_item_name(prefix, item.name, "PNG", False, frame))
            _require(len(targets) <= 65)
        branches.append(dict(path=list(path), node=name, prefix=prefix))
    _require(len({n.casefold() for n in targets}) == len(targets) and
             all(len(os.fsencode(folder / n)) < 250 for n in targets))
    return dict(directory=str(folder), parent=parent, main=str(folder / targets[0]),
                branches=branches, filenames=targets)


def reserve(layout):
    folder, parent = destination(layout["directory"])
    _require(parent == layout["parent"])
    try:
        folder.mkdir()
        return identity(folder)
    except OSError as error:
        raise QueryError("UNSAFE_OUTPUT", "无法独占创建隔离目录，请重新核对路径") from error


def verify(layout, stamp):
    folder = Path(layout["directory"])
    for parent in folder.parents[1:]:
        identity(parent)
    _require(identity(folder.parent) == layout["parent"] and identity(folder) == stamp)
    for child in checked(folder.iterdir()):
        _require(child.name in layout["filenames"] and not child.is_symlink() and child.is_file())
    return folder


def release(layout, stamp):
    folder = verify(layout, stamp)
    if not any(folder.iterdir()):
        folder.rmdir()
