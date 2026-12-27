"""从核对过的单图或图块组装新的打包 UDIM。临时目录只存本次生成的文件。"""

from contextlib import contextmanager
from hashlib import sha256
from os.path import samestat
from pathlib import Path
from secrets import token_hex
from tempfile import mkdtemp

from ._core import QueryError, checked
from ._materials import resolve
from ._textures import MAX_BYTES, file_hash
from ._udim import TOTAL_BYTES, extension, inspect_set


def _read(source):
    if isinstance(source, Path):
        with source.open("rb") as f:
            data = f.read(MAX_BYTES+1)
    else:
        data = source.data
    if not 0 < len(data) <= MAX_BYTES:
        raise QueryError("IMAGE_LIMIT", "图块字节数超出范围")
    return data


@contextmanager
def _stage(sources, hashes, suffix):
    """只回收本次独占创建且字节未变的常规文件。目录内出现其他内容时保留现场。"""
    folder = Path(mkdtemp(prefix="bt-udim-"))
    identity = folder.stat()
    created = {}
    try:
        total = 0
        for n, item in checked(sources.items()):
            data = _read(item)
            total += len(data)
            if total > TOTAL_BYTES:
                raise QueryError("IMAGE_LIMIT", "替换后整组超过 256 MiB")
            if sha256(data).hexdigest() != hashes[n]:
                raise QueryError("STALE_PLAN", "准备期间图块内容改变", tile=n)
            file = folder/f"tile.{n}{suffix}"
            with file.open("xb") as f:
                created[file] = (file.stat(), hashes[n])
                f.write(data)
        yield folder
    finally:
        try:
            if folder.is_symlink() or not folder.is_dir():
                raise OSError
            if not samestat(identity, folder.stat()):
                raise OSError
            conflict = False
            for file, (stamp, fingerprint) in created.items():
                try:
                    if (file.is_symlink() or not file.is_file() or not samestat(stamp, file.stat())
                            or file_hash(file) != fingerprint):
                        raise OSError
                    file.unlink()
                except (OSError, QueryError):
                    conflict = True
            if conflict:
                raise OSError
            folder.rmdir()
        except (OSError, QueryError) as exc:
            raise QueryError("STAGING_CONFLICT", "临时文件发生变化，请核实本次 UDIM 目录",
                             directory=folder.name) from exc


def _build(bpy, record, original, folder, suffix, hashes):
    copy = bpy.data.images.load(str(folder/("tile.1001"+suffix)), check_existing=False)
    record["image_copy"] = copy.session_uid
    copy.name = original.name + " (Local)"
    copy.source = "TILED"
    copy.filepath = str(folder/("tile.<UDIM>"+suffix))
    for n in sorted(hashes):
        if n not in {t.number for t in copy.tiles}:
            copy.tiles.new(n)
    copy.reload()  # 只刷新新建的外部临时集。打包完成后不再从磁盘刷新。
    labels = {t.number: t.label for t in original.tiles}
    if {t.number for t in copy.tiles} != set(hashes):
        raise QueryError("CHANGE_MISMATCH", "新图块列表与计划不一致")
    for t in copy.tiles:
        t.label = labels[t.number]
    copy.colorspace_settings.name = original.colorspace_settings.name
    copy.alpha_mode = original.alpha_mode
    copy.use_half_precision = original.use_half_precision
    copy.use_view_as_render = original.use_view_as_render
    copy.display_aspect = original.display_aspect
    copy.seam_margin = original.seam_margin
    copy.pack()
    # 不能让后续解包指向用户原图或已清理的临时目录。
    prefix = "//BT_UDIM_"+token_hex(12)
    copy.filepath_raw = prefix+".<UDIM>"+suffix
    for packed in copy.packed_files:
        packed.filepath = prefix+f".{packed.tile_number}"+suffix
    copy.buffers_free()
    return copy


def isolate(bpy, record, node, donor_info):
    spec = record["spec"]
    n, source_tile = spec["tile"], spec["replacement_tile"]
    uid, other = spec["image_uid"], spec["replacement_uid"]
    original = resolve(bpy.data.images, uid, "IMAGE")
    old = record["before"]["source"]
    state, sources, hashes = inspect_set(bpy, original, n, spec["required_tiles"], old["sha256"] is None)
    if state["content"] != old["content"]:
        raise QueryError("STALE_PLAN", "组装前图块内容发生变化")
    if uid == other:
        sources[n] = sources[source_tile]
        hashes[n] = donor_info["sha256"]
    else:
        donor = resolve(bpy.data.images, other, "IMAGE")
        if source_tile is None:
            sources[n] = donor.packed_file or Path(bpy.path.abspath(donor.filepath, library=donor.library))
        else:
            sources[n] = inspect_set(bpy, donor, source_tile)[1][source_tile]
        hashes[n] = donor_info["sha256"]
    suffix = extension(original.filepath)
    with _stage(sources, hashes, suffix) as folder:
        copy = _build(bpy, record, original, folder, suffix, hashes)
    # 临时文件清理后逐块验证包内数据及实际解码结果。
    sizes = {tile.number: list(tile.size) for tile in checked(copy.tiles)}
    if not all(w > 0 and h > 0 for w, h in sizes.values()):
        raise QueryError("DECODE_FAILED", "独立图块无法解码")
    meta, _, actual = inspect_set(bpy, copy, n)
    if (not meta["packed"] or actual != hashes or meta["color_space"] != old["color_space"]
            or meta["alpha_mode"] != old["alpha_mode"]):
        raise QueryError("CHANGE_MISMATCH", "打包图块、颜色空间或透明度设置与计划不符")
    node.image = copy
    if node.image != copy or copy.users != 1:
        raise QueryError("CHANGE_MISMATCH", "独立 UDIM 未正确绑定")
    return dict(image_uid=copy.session_uid, packed=True, tile=n, total=len(actual), size=sizes[n],
                sha256=actual[n], content=meta["content"], color_space=meta["color_space"])
