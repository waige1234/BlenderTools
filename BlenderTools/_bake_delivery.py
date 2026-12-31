"""先在同卷独占目录保存并核验，恢复现场后逐文件无覆盖交付。"""

import os
from pathlib import Path
from secrets import token_hex

from . import _compositor_paths as paths, _still_files as files
from ._core import QueryError, checked, recovery_scope


def reserve(plan):
    info = plan["report"]
    output = info["output"]
    folder = Path(output["directory"])/("bt-bake-"+token_hex(8))
    names = [item["file"] for item in output["files"]]
    if any(len(os.fsencode(folder/name)) >= 250 for name in names):
        raise QueryError("UNSAFE_OUTPUT", "暂存路径过长")
    layout = dict(directory=str(folder), parent=output["identity"], filenames=names)
    return dict(layout=layout, stamp=paths.reserve(layout), delivered=[], images=[], confirmed={})


def _inspect(path, size):
    image = files.inspect_png(path, size)
    if (image["bits"], image["channels"]) != (8, 3):
        raise QueryError("OUTPUT_MISMATCH", "需要 RGB8 PNG")
    return image


def _save(image, path, scene):
    image.save_render(str(path), scene=scene)


def stage(record, scene, targets):
    layout, stamp = record["layout"], record["stamp"]
    for name, image in checked(zip(layout["filenames"], targets, strict=True)):
        folder = paths.verify(layout, stamp)
        path = folder/name
        if os.path.lexists(path) or not image.is_dirty:
            raise QueryError("OUTPUT_MISMATCH", "暂存位置被占用或目标未烘焙")
        _save(image, path, scene)
        record["images"].append(_inspect(path, list(image.size)))
        if record.get("margin_px"):
            record["atlas_file"] = files._regular(path)


def checked_atlas_path(record):
    """边距复核只读受控的暂存文件。交付时仍按原流程复核占用和内容。"""
    image, = record["images"]
    folder = paths.verify(record["layout"], record["stamp"])
    path = folder/image["file"]
    if files._regular(path) != record["atlas_file"] or _inspect(path, image["size"]) != image:
        raise QueryError("OUTPUT_CHANGED", "待复核的图集文件已改变")
    return path


def _move(src, dst):
    if os.name == "nt":
        src.rename(dst)
    else:
        os.link(src, dst, follow_symlinks=False)
        src.unlink()


def _verify(record):
    layout, stamp = record["layout"], record["stamp"]
    folder = paths.verify(layout, stamp)
    pending = set(layout["filenames"])-set(record["delivered"])
    if {p.name for p in folder.iterdir()} != pending:
        raise QueryError("OUTPUT_CHANGED", "暂存清单不符")
    for image in checked(record["images"]):
        name = image["file"]
        dst = folder.parent/name
        if name in pending:
            if os.path.lexists(dst):
                raise QueryError("OUTPUT_OCCUPIED", "交付路径已被占用", file=name)
            path = folder/name
            if record.get("margin_px") and files._regular(path) != record["atlas_file"]:
                raise QueryError("OUTPUT_CHANGED", "已复核的图集文件被替换", file=name)
        else:
            if not os.path.lexists(dst) or list(files._regular(dst)) != record["confirmed"].get(name):
                raise QueryError("OUTPUT_CHANGED", "已交付文件身份改变", file=name)
            path = dst
        if _inspect(path, image["size"]) != image:
            raise QueryError("OUTPUT_CHANGED", "图像内容改变", file=name)


def deliver(record):
    _verify(record)
    folder = Path(record["layout"]["directory"])
    for image in checked(record["images"]):
        name = image["file"]
        if name in record["delivered"]:
            continue
        folder = paths.verify(record["layout"], record["stamp"])
        src, dst = folder/name, folder.parent/name
        if _inspect(src, image["size"]) != image:
            raise QueryError("OUTPUT_CHANGED", "暂存图像改变", file=name)
        with recovery_scope():
            _move(src, dst)
            record["delivered"].append(name)
            record["confirmed"][name] = list(files._regular(dst))
    with recovery_scope():
        _verify(record)
        paths.release(record["layout"], record["stamp"])
    return dict(restored=True, directory=str(folder.parent), files=record["images"],
                delivered=list(record["delivered"]), staging=None)


def progress(record):
    saved = list(record["delivered"])
    remaining = [n for n in record["layout"]["filenames"] if n not in saved]
    return dict(delivered=saved, remaining=remaining, staging=record["layout"]["directory"])
