"""原始材质槽和贴图依赖。只读节点与图像元数据，不加载、解包或改写图像。"""

from collections import defaultdict
import os
from stat import S_ISREG

from ._core import checked, check_time
from ._plans import _validate_uid
from ._queries import _host, _invalid, _ordered, _ref, _target


def _key(value):
    # 链接两端可能是同一 RNA 节点的不同 Python 包装。指针仅在本次遍历内使用。
    return value.as_pointer() if hasattr(value, "as_pointer") else id(value)


def _textures(tree, warnings):
    """每张节点树只扫一次。组内多个输出和静音旁路只判可能相关，不猜具体求值分支。"""
    pending, seen, images = [tree], set(), []
    inputs, uncertain, todo = defaultdict(list), set(), []
    while pending:
        check_time()
        current = pending.pop()
        key = _key(current)
        if key in seen:
            continue
        seen.add(key)
        for node in checked(current.nodes):
            ident = _key(node)
            if getattr(node, "mute", False):
                uncertain.add(ident)
            if node.type == "GROUP":
                if node.node_tree is None:
                    warnings.add("MISSING_NODE_GROUP")
                else:
                    pending.append(node.node_tree)
                    inputs[ident].append(_key(node.node_tree))
                    uncertain.add(ident)
            elif node.type == "OUTPUT_MATERIAL" and key == _key(tree) and node.is_active_output:
                todo.append((ident, 2))
            elif node.type == "GROUP_OUTPUT" and node.is_active_output:
                inputs[key].append(ident)
            elif node.type in ("TEX_IMAGE", "TEX_ENVIRONMENT") or getattr(node, "image", None) is not None:
                images.append((current, node))
        for link in checked(getattr(current, "links", ())):
            if link.is_valid and not link.is_muted:
                inputs[_key(link.to_node)].append(_key(link.from_node))
    if not todo:
        warnings.add("NO_MATERIAL_OUTPUT")
    rank = {}
    while todo:
        check_time()
        ident, level = todo.pop()
        if ident in uncertain:
            level = 1
        if rank.get(ident, 0) >= level:
            continue
        rank[ident] = level
        todo.extend((source, level) for source in checked(inputs[ident]))
    for current, node in checked(images):
        level = 0 if getattr(node, "mute", False) else rank.get(_key(node), 0)
        yield current, node, ("UNUSED", "POSSIBLE", "OUTPUT")[level]


def _file_status(bpy, image, path, check_files):
    if not path:
        return "NO_PATH"
    library = image.library
    if path.startswith("//"):
        if not bpy.data.filepath and (library is None or library.filepath.startswith("//")):
            return "UNSAVED_RELATIVE"
    elif not os.path.isabs(path):
        return "UNRESOLVED"
    if not check_files:
        return "UNCHECKED"
    try:
        absolute = bpy.path.abspath(path, library=library)
        if not os.path.isabs(absolute):
            return "UNRESOLVED"
        check_time()
        return "EXISTS" if S_ISREG(os.stat(absolute).st_mode) else "NOT_FILE"
    except (FileNotFoundError, NotADirectoryError):
        return "MISSING"
    except (OSError, ValueError):
        return "ACCESS_ERROR"


def _image_info(bpy, image, check_files):
    source = image.source
    path = getattr(image, "filepath", "")
    packed_count = len(getattr(image, "packed_files", ())) or int(image.packed_file is not None)
    packed = bool(packed_count)
    tiled = source == "TILED"
    if tiled:
        packed = packed and packed_count >= len(image.tiles)
    if packed:
        status = "PACKED"
    elif source == "FILE" or source == "MOVIE":
        status = _file_status(bpy, image, path, check_files)
    else:
        # 不把序列首帧、UDIM 模板或当前帧缓存当成全套文件。
        status = source
    # Windows 的 basename 会把 Blender 的 //目录/图片 误作 UNC 共享根。
    return dict(_ref(image), source=source, status=status, file=path.replace("\\", "/").rsplit("/", 1)[-1],
                relative=path.startswith("//"), packed=packed, packed_count=packed_count,
                external=not packed and source in {"FILE", "MOVIE", "TILED", "SEQUENCE"},
                dirty=getattr(image, "is_dirty", False),
                color_space=getattr(getattr(image, "colorspace_settings", None), "name", None),
                alpha_mode=getattr(image, "alpha_mode", None))


def material_report(bpy, obj, *, offset=0, limit=20, check_files=False):
    """按实际槽与图像节点列明细。汇总按材质及图像身份去重，保留原导出摘要的 total。"""
    warnings, blockers = set(), set()
    materials, images, external = {}, {}, []
    names = set()
    items = []
    references = empty_slots = empty_nodes = unused = 0
    for index, slot in enumerate(checked(obj.material_slots)):
        mat = slot.material
        if mat is None:
            empty_slots += 1
            warnings.add("EMPTY_MATERIAL_SLOT")
            nodes = ()
        else:
            key = _key(mat)
            if key not in materials:
                warnings.add("CHECK_MATERIALS")
                materials[key] = list(_textures(mat.node_tree, warnings)) if mat.node_tree else []
            nodes = materials[key]
        # 即使没有图像节点也保留槽位。共用材质的多个槽分别列出。
        for tree, node, connection in checked(nodes or [(None, None, "NONE")]):
            info = None
            if connection == "UNUSED":
                unused += 1
                warnings.add("UNUSED_TEXTURE")
            elif connection == "POSSIBLE":
                warnings.add("CHECK_TEXTURE_PATH")
            if node is not None and node.image is None:
                empty_nodes += 1
                warnings.add("EMPTY_TEXTURE_NODE")
            elif node is not None:
                image = node.image
                if image.session_uid not in images:
                    info = images[image.session_uid] = _image_info(bpy, image, check_files)
                    if info["external"]:
                        warnings.add("EXTERNAL_IMAGES")
                        external.append(image)
                        name = info["file"].casefold()
                        if name and name in names:
                            warnings.add("TEXTURE_NAME_COLLISION")
                        names.add(name)
                    if info["dirty"]:
                        warnings.add("DIRTY_IMAGE")
                    if info["source"] != "FILE":
                        warnings.add("CHECK_IMAGE_SOURCE")
                info = images[image.session_uid]
                if info["status"] in {"MISSING", "NOT_FILE", "NO_PATH"}:
                    (blockers if connection == "OUTPUT" else warnings).add("MISSING_TEXTURE")
                elif info["status"] in {"ACCESS_ERROR", "UNSAVED_RELATIVE", "UNRESOLVED"}:
                    warnings.add("UNRESOLVED_TEXTURE")
            if offset <= references < offset+limit:
                items.append(dict(slot=index, link=getattr(slot, "link", None),
                                  material=_ref(mat) if hasattr(mat, "session_uid") else None,
                                  tree=getattr(tree, "name", None), node=getattr(node, "name", None),
                                  connection=connection, image=info))
            references += 1
    more = offset + limit < references
    return dict(total=len(materials), slots=len(obj.material_slots), empty_slots=empty_slots,
                images=len(images), external=len(external), examples=[_ref(i) for i in _ordered(external)[:5]],
                packed=sum(i["packed"] for i in checked(images.values())),
                generated=sum(i["source"] == "GENERATED" for i in checked(images.values())),
                missing=sum(i["status"] in {"MISSING", "NOT_FILE", "NO_PATH"} for i in checked(images.values())),
                empty_nodes=empty_nodes, unused=unused, check_files=check_files,
                warnings=sorted(warnings-blockers), blockers=sorted(blockers), references=references,
                items=items, offset=offset, limit=limit, next_offset=offset+limit if more else None, truncated=more)


def material_dependencies(*, object_uid, offset=0, limit=20, check_files=False):
    """检查当前场景对象的原始材质槽、组内图像节点、打包状态和外部依赖。不改选区或载入图片。

    total 为按槽与节点分页的行数，无图片时仍列出该槽。materials 与 images 分别按身份去重。
    OUTPUT 是到活动输出的节点连接，POSSIBLE 表示经过组或静音旁路，UNUSED 表示未接入。
    check_files=True 才查询单文件元数据。序列、UDIM、复杂节点及格式转换须另验。
    """
    _validate_uid("object_uid", object_uid)
    if type(offset) is not int or offset < 0:
        _invalid("offset", "offset 须为非负整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 到 100 的整数")
    if type(check_files) is not bool:
        _invalid("check_files", "check_files 须为布尔值")

    def read():
        bpy, scene, layer = _host()
        obj = _target(scene, layer, None, object_uid, expected=None)
        report = material_report(bpy, obj, offset=offset, limit=limit, check_files=check_files)
        report.update(object=_ref(obj), materials=report["total"], total=report["references"])
        return report
    return read
