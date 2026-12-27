"""按图块编号检查 UDIM。原文件与包内字节分开处理，图像缓存不作为缺块依据。"""

from collections import Counter
from hashlib import sha256
from pathlib import Path

from ._core import QueryError, checked
from ._exchange_materials import _basename, _image_info, _tile_path
from ._material_state import local, _value
from ._materials import paging, resolve
from ._plans import _validate_uid, digest
from ._queries import _host, _invalid, _page
from ._textures import MAX_BYTES, file_hash, inspect_image


MAX_TILES = 100
TOTAL_BYTES = 256 * 1024 * 1024


def extension(path):
    # Windows 的 Path 会把 Blender 的 //相对文件名 当成共享根。
    return Path(_basename(path)).suffix.lower()


def number(key, value):
    if type(value) is not int or not 1001 <= value <= 2000:
        _invalid(key, "需要 1001 到 2000 的整数图块号")


def required(values):
    if type(values) not in (tuple, list) or len(values) > 1000:
        _invalid("required_tiles", "需要图块号数组")
    for n in values:
        number("required_tiles", n)
    if len(set(values)) != len(values):
        _invalid("required_tiles", "图块号不能重复")
    return sorted(values)


def _rows(bpy, image, check_files, expected):
    if image.source != "TILED":
        raise QueryError("TYPE_MISMATCH", "需要 UDIM 多图块图像")
    info = _image_info(bpy, image, check_files, 0, len(image.tiles))
    tiles = info.pop("tiles")
    entries = {t.number: t for t in image.tiles}
    rows = []
    for item in checked(tiles["items"]):
        tile = entries[item["number"]]
        status = item["status"]
        if not tiles["ambiguous"] and tile.is_generated_tile and status != "PACKED":
            status = "GENERATED"
        rows.append(dict(item, status=status, label=tile.label))
    for n in set(expected) - entries.keys():
        rows.append(dict(number=n, status="UNDECLARED", label=None, file=None))
    for row in rows:
        v, u = divmod(row["number"]-1001, 10)
        row.update(u=u, v=v, required=row["number"] in expected)
    info.update(users=image.users, ambiguous=tiles["ambiguous"] or len(entries) != len(image.tiles))
    return info, sorted(rows, key=lambda x: x["number"])


def udim_tiles(*, image_uid, required_tiles=(), check_files=False, offset=0, limit=20):
    """按 UDIM 号分页列出声明的图块及明确要求但未声明的缺块。u、v 为零基坐标。

    已打包的图块按 tile_number 关联。check_files 仅检查文件元数据，不解码或切换活动图块。
    required_tiles 只列实际需要的图块，不自动把编号间隙当成缺失。complete 表示所有行都确认有来源。
    """
    _validate_uid("image_uid", image_uid)
    paging(offset, limit)
    expected = required(required_tiles)
    if type(check_files) is not bool:
        _invalid("check_files", "需要布尔值")

    def read():
        bpy = _host()[0]
        image = resolve(bpy.data.images, image_uid, "IMAGE")
        info, rows = _rows(bpy, image, check_files, expected)
        counts = Counter(row["status"] for row in rows)
        return dict(_page(rows, offset, limit, dict), image=info, declared=len(image.tiles),
                    counts=dict(counts), check_files=check_files, has_data=image.has_data,
                    complete=bool(rows) and not info["ambiguous"] and set(counts) <= {"PACKED", "EXISTS"})
    return read


def _sources(bpy, image, rows):
    packed = {p.tile_number: p.packed_file for p in image.packed_files}
    sources = {}
    for row in checked(rows):
        n = row["number"]
        if row["status"] == "PACKED":
            sources[n] = packed[n]
        elif row["status"] == "EXISTS":
            sources[n] = Path(bpy.path.abspath(_tile_path(image.filepath, n), library=image.library))
    return sources


def _hashes(sources):
    values, total = {}, 0
    for n, item in checked(sources.items()):
        try:
            size = item.stat().st_size if isinstance(item, Path) else item.size
            total += size
            if not 0 < size <= MAX_BYTES or total > TOTAL_BYTES:
                raise QueryError("IMAGE_LIMIT", "图块为空或超过单块 128 MiB、整组 256 MiB 上限")
            values[n] = file_hash(item) if isinstance(item, Path) else sha256(item.data).hexdigest()
        except OSError as exc:
            raise QueryError("IMAGE_ACCESS", "图块读取失败", tile=n) from exc
    return values


def inspect_set(bpy, image, selected, expected=(), repair=False):
    local(image)
    if (image.is_dirty or image.asset_data or image.type != "IMAGE" or image.use_multiview
            or getattr(image, "animation_data", None)):
        raise QueryError("UNSAFE_IMAGE", "需要本地未修改的普通静态 UDIM")
    if image.source != "TILED":
        raise QueryError("TYPE_MISMATCH", "需要 UDIM 多图块图像")
    if len(image.tiles) > MAX_TILES:
        raise QueryError("IMAGE_LIMIT", "一次编辑最多 100 个图块")
    info, rows = _rows(bpy, image, True, expected)
    if extension(image.filepath) not in {".png", ".jpg", ".jpeg", ".exr", ".tga", ".tif", ".tiff", ".bmp"}:
        raise QueryError("IMAGE_FORMAT", "不支持此图块文件扩展名")
    if info["ambiguous"] or not _tile_path(image.filepath, selected):
        raise QueryError("UNSAFE_UDIM", "图块号或文件模板不明确")
    ids = {t.number for t in image.tiles}
    if any(not 1001 <= tile <= 2000 for tile in ids):
        raise QueryError("UNSAFE_UDIM", "编辑范围为 1001 至 2000")
    if selected not in ids or 1001 not in ids:
        raise QueryError("UNDECLARED_TILE", "目标和 1001 必须在图像中声明")
    bad = [r["number"] for r in rows if r["status"] not in ("PACKED", "EXISTS")
           and not (repair and r["number"] == selected and r["status"] == "MISSING")]
    if bad:
        raise QueryError("INCOMPLETE_UDIM", "缺块、生成块或来源无法确认", tiles=bad[:20], total=len(bad))
    sources = _sources(bpy, image, rows)
    values = _hashes(sources)
    meta = [(t.number, t.label, t.generated_type, t.generated_width, t.generated_height,
             t.use_generated_float, list(t.generated_color)) for t in image.tiles]
    settings = (image.filepath, image.use_fake_user, image.use_view_as_render, image.use_half_precision,
                image.use_deinterlace, list(image.display_aspect), image.seam_margin,
                {k: _value(image[k]) for k in image.keys()}, meta,
                sorted((p.tile_number, p.filepath) for p in image.packed_files))
    info.update(tile=selected, total=len(rows), sha256=values.get(selected), content=digest(values),
                settings=digest(settings), counts=dict(Counter(r["status"] for r in rows)))
    return info, sources, values


def image_state(bpy, spec, copy_uid=None):
    uid, other = spec["image_uid"], spec["replacement_uid"]
    n, source_tile = spec["tile"], spec["replacement_tile"]
    image = resolve(bpy.data.images, uid, "IMAGE")
    original, _, hashes = inspect_set(bpy, image, n, spec["required_tiles"], uid != other or n != source_tile)
    states = {uid: original}
    if uid == other:
        if source_tile not in hashes:
            raise QueryError("UNDECLARED_TILE", "供图块不可用", tile=source_tile)
        original["replacement_sha256"] = hashes[source_tile]
    else:
        donor = resolve(bpy.data.images, other, "IMAGE")
        if source_tile is None:
            states[other] = inspect_image(bpy, donor)
        else:
            states[other] = inspect_set(bpy, donor, source_tile)[0]
        if (donor.colorspace_settings.name != image.colorspace_settings.name or
                donor.alpha_mode != image.alpha_mode):
            raise QueryError("IMAGE_SETTINGS", "UDIM 共用颜色空间与透明度设置，供图必须匹配")
        if extension(donor.filepath) != extension(image.filepath):
            raise QueryError("IMAGE_FORMAT", "供图与原图的文件扩展名必须一致")
    if copy_uid is not None:
        states[copy_uid] = inspect_set(bpy, resolve(bpy.data.images, copy_uid, "IMAGE"), n)[0]
    return states
