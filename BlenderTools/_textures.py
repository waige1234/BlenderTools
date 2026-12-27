"""按着色实例检查图像引用。查询不触发解码，写入计划另核对原始字节。"""

from collections import Counter
from hashlib import sha256
from itertools import chain

from ._core import QueryError, checked, check_time
from ._exchange_materials import _image_info, _MISSING
from ._material_state import local, _value
from ._materials import describe, resolve
from ._plans import _validate_uid, digest
from ._queries import _host, _invalid, _ordered, _page, _ref, _uid
from ._shader_graph import Graph
from ._shaders import TARGETS, _options, _text


MAX_BYTES = 128 * 1024 * 1024


def _metadata(bpy, image, check_files):
    info = _image_info(bpy, image, check_files, 0, 5)
    return dict(info, users=image.users, has_data=image.has_data, is_data=image.colorspace_settings.is_data,
                missing=info["status"] in _MISSING or bool(info["tiles"] and info["tiles"]["missing"]))


def _space(image, name):
    if name is not None and name not in image.colorspace_settings.bl_rna.properties["name"].enum_items.keys():
        raise QueryError("COLOR_SPACE", "当前颜色配置没有此输入颜色空间")


def texture_dependencies(*, material_uid=None, image_uid=None, expected_space=None, check_files=False,
                         target="CYCLES", max_depth=8, offset=0, limit=20):
    """按材质查图像节点，或按图像反查全文件材质的实例路径。至少给一个 UID，同时给出则取交集。

    分开统计数据块用户、实际节点、展开引用和输出连通性。expected_space 按当前配置精确比较，
    不从文件名推断用途。check_files 只查文件元数据，缓存不能证明外部文件存在。不读取像素。
    """
    if material_uid is None and image_uid is None:
        _invalid("material_uid", "请指定材质或图像 UID")
    for key, value in (("material_uid", material_uid), ("image_uid", image_uid)):
        if value is not None:
            _validate_uid(key, value)
    if expected_space is not None:
        _text("expected_space", expected_space)
    if type(check_files) is not bool:
        _invalid("check_files", "需要布尔值")
    if type(target) is not str or target not in TARGETS:
        _invalid("target", "需要有效的输出目标")
    _options(offset, limit, max_depth)

    def read():
        bpy, _, _ = _host()
        materials = ([resolve(bpy.data.materials, material_uid, "MATERIAL")] if material_uid
                     else _ordered(bpy.data.materials))
        images, rows, warnings = {}, [], set()
        counts, nodes, paths = Counter(), set(), Counter()

        def info(image):
            if image is None:
                return None
            uid = image.session_uid
            if uid not in images:
                _space(image, expected_space)
                data = _metadata(bpy, image, check_files)
                data["space_match"] = None if expected_space is None else data["color_space"] == expected_space
                images[uid] = data
            return images[uid]

        selected = resolve(bpy.data.images, image_uid, "IMAGE") if image_uid else None
        visited = 0
        for mat in checked(materials):
            if mat.node_tree is None:
                continue
            graph = Graph(mat.node_tree, max_depth, target)
            warnings.update(graph.warnings)
            visited += len(graph.nodes)
            if visited > 100000:
                raise QueryError("GRAPH_LIMIT", "图像反查展开超过十万节点，请限定材质或深度")
            for (path, name), node in checked(graph.nodes.items()):
                if node.type not in {"TEX_IMAGE", "TEX_ENVIRONMENT"}:
                    continue
                uid = _uid(node.image)
                if image_uid and uid != image_uid:
                    continue
                meta = info(node.image)
                status = graph.status(path, chain(node.inputs, node.outputs))
                counts[status] += 1
                tree = graph.trees[path]
                nodes.add((tree.session_uid, name))
                paths[uid] += 1
                rows.append((mat, tree, path, name, node.type, status, meta))

        def row(item):
            mat, tree, path, name, kind, status, meta = item
            return dict(material=describe(mat), tree=_ref(tree), path=list(path), node=name, type=kind,
                        connection=status, image=meta, instances=paths[meta["uid"]] if meta else 0)

        totals = list(images.values())
        return dict(_page(rows, offset, limit, row), image=info(selected), images=len(totals),
                    nodes=len(nodes), empty=paths[None], connections=dict(counts),
                    missing=sum(m["missing"] for m in totals),
                    mismatches=sum(m["space_match"] is False for m in totals),
                    complete=not warnings, warnings=sorted(warnings), expected_space=expected_space,
                    target=target, check_files=check_files, max_depth=max_depth)
    return read


def file_hash(path):
    """只读有限大小的常规文件。再次打开前后的状态由调用方独立核验。"""
    try:
        with open(path, "rb") as stream:
            h, size = sha256(), 0
            while True:
                check_time()
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_BYTES:
                    raise QueryError("IMAGE_LIMIT", "单张图像的原始文件超过 128 MiB")
                h.update(chunk)
            if not size:
                raise QueryError("EMPTY_FILE", "图像文件为空")
            return h.hexdigest()
    except OSError as exc:
        raise QueryError("IMAGE_ACCESS", "无法读取外部图像") from exc


def inspect_image(bpy, image, allow_missing=False):
    local(image)
    if (image.source != "FILE" or image.use_multiview or getattr(image, "animation_data", None)
            or image.asset_data or image.type != "IMAGE" or image.is_dirty):
        raise QueryError("UNSAFE_IMAGE", "仅支持本地、未修改、无动画的普通单图")
    meta = _metadata(bpy, image, True)
    status = meta["status"]
    if status == "PACKED":
        packed = image.packed_file
        if meta["packed_count"] != 1 or not packed or not 0 < packed.size <= MAX_BYTES:
            raise QueryError("UNSAFE_IMAGE", "只支持非空且不超过 128 MiB 的单个打包文件")
        value = sha256(packed.data).hexdigest()
    elif status == "EXISTS":
        value = file_hash(bpy.path.abspath(image.filepath, library=image.library))
    elif allow_missing and status == "MISSING":
        value = None
    else:
        raise QueryError("IMAGE_UNAVAILABLE", "找不到可用图像源", status=status, uid=image.session_uid)
    # 渲染可以改变缓存驻留。不要把 has_data 放进事务签名。
    meta.pop("has_data")
    meta.update(sha256=value, settings=digest((image.filepath, image.use_fake_user, image.use_view_as_render,
                                              image.use_half_precision, image.use_deinterlace,
                                              list(image.display_aspect), image.seam_margin,
                                              {k: _value(image[k]) for k in image.keys()})))
    return meta


def image_state(bpy, spec, copy_uid=None):
    images = {}
    for uid in (spec["image_uid"], spec["replacement_uid"], copy_uid):
        if uid and uid not in images:
            image = resolve(bpy.data.images, uid, "IMAGE")
            missing_ok = uid == spec["image_uid"] and uid != spec["replacement_uid"]
            images[uid] = inspect_image(bpy, image, allow_missing=missing_ok)
    return images


def isolate(bpy, record, node, source):
    """只对新图像打包和解码。保留原图及替换来源的文件与缓存。"""
    spec = record["spec"]
    donor = resolve(bpy.data.images, spec["replacement_uid"], "IMAGE")
    image = donor.copy()
    record["image_copy"] = image.session_uid
    if not image.packed_file:
        # 先校验供图磁盘内容，避免不经检查地打包变更后的文件。
        if file_hash(bpy.path.abspath(donor.filepath, library=donor.library)) != source["sha256"]:
            raise QueryError("STALE_PLAN", "替换图像在复制前已变化")
        image.pack()
    image.colorspace_settings.name = spec["color_space"] or source["color_space"]
    # reload 会尝试从磁盘刷新已打包的来源。只释放副本缓存，按打包字节解码。
    image.buffers_free()
    if not all(image.size) or not image.has_data:
        raise QueryError("DECODE_FAILED", "无法解码独立图像副本")
    meta = inspect_image(bpy, image)
    if (not meta["packed"] or meta["sha256"] != source["sha256"] or meta["alpha_mode"] != source["alpha_mode"]
            or meta["color_space"] != (spec["color_space"] or source["color_space"])):
        raise QueryError("CHANGE_MISMATCH", "副本内容、颜色空间或透明度设置不符")
    node.image = image
    if node.image != image or image.users != 1:
        raise QueryError("CHANGE_MISMATCH", "贴图未独立绑定")
    return dict(image_uid=image.session_uid, packed=True, color_space=meta["color_space"],
                sha256=meta["sha256"], size=list(image.size))
