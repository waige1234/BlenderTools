"""原始材质槽和文件内引用。只查真实槽位，不展开求值实例。"""

from collections import Counter

from ._core import QueryError, checked
from ._plans import _validate_uid
from ._queries import _host, _identity, _invalid, _ordered, _page, _ref, _target, _uid


def paging(offset, limit):
    if type(offset) is not int or offset < 0:
        _invalid("offset", "offset 须为非负整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 到 100 的整数")


def resolve(blocks, uid, kind):
    block = next((b for b in checked(blocks) if b.session_uid == uid), None)
    if block is None:
        raise QueryError("NOT_FOUND", "当前文件中找不到指定数据块", kind=kind, uid=uid)
    return block


def describe(block):
    if block is None:
        return None
    return dict(_ref(block), users=block.users, editable=block.is_editable,
                override=block.override_library is not None)


def _stored(obj, index):
    materials = getattr(obj.data, "materials", ())
    return materials[index] if index < len(materials) else None


def _slot(obj, index):
    slot = obj.material_slots[index]
    return dict(index=index, link=slot.link, owner=_ref(obj if slot.link == "OBJECT" else obj.data),
                active=obj.active_material_index == index, material=describe(slot.material),
                data_material=_ref(_stored(obj, index)))


def material_slots(*, object_uid, offset=0, limit=20):
    """当前场景的原始材质槽。按零基槽号分页，列出 OBJECT 或 DATA 归属、有效材质及底层数据材质。

    原始网格另统计分配面数。编辑中的网格和非网格返回空面数，不切模式或同步网格。
    数据块 users 包含非槽引用。按材质 UID 查文件内有效槽和被覆盖的槽请用 material_users。
    """
    _validate_uid("object_uid", object_uid)
    paging(offset, limit)

    def read():
        _, scene, layer = _host()
        obj = _target(scene, layer, None, object_uid, expected=None)
        mesh = obj.data if obj.type == "MESH" else None
        faces = None
        if mesh is not None and not mesh.is_editmode:
            faces = Counter(p.material_index for p in checked(mesh.polygons))
        count = len(obj.material_slots)
        page = _page(range(count), offset, limit, lambda i: dict(
            _slot(obj, i), faces=None if faces is None else faces[i]))
        return dict(page, object=_identity(obj), data_users=getattr(obj.data, "users", None),
                    empty=sum(s.material is None for s in checked(obj.material_slots)),
                    face_source="ORIGINAL" if faces is not None else None,
                    faces_without_slot=None if faces is None else
                    sum(n for i, n in faces.items() if not 0 <= i < count))
    return read


def material_users(*, material_uid, offset=0, limit=20):
    """按材质 UID 查全文件对象槽。按对象名、UID、槽号分页，含场景外对象和被对象槽覆盖的底层材质。

    effective 表示当前槽实际引用，backing 表示底层数据槽引用。对象、有效槽、底层槽和 ID.users 分开计数。
    不含没有对象的孤立网格、几何节点求值结果或非槽引用。
    """
    _validate_uid("material_uid", material_uid)
    paging(offset, limit)

    def read():
        bpy, scene, layer = _host()
        mat = resolve(bpy.data.materials, material_uid, "MATERIAL")
        scene_ids = {_uid(o) for o in checked(scene.objects)}
        layer_ids = {_uid(o) for o in checked(layer.objects)}
        matches, objects, stored = [], set(), set()
        effective_slots = 0
        for obj in _ordered(bpy.data.objects):
            for i, slot in enumerate(checked(obj.material_slots)):
                effective = _uid(slot.material) == material_uid
                backing = _uid(_stored(obj, i)) == material_uid
                if effective:
                    objects.add(obj.session_uid)
                    effective_slots += 1
                if backing:
                    stored.add((_uid(obj.data), i))
                if effective or backing:
                    matches.append((obj, i, effective, backing))

        def row(item):
            obj, i, effective, backing = item
            return dict(_slot(obj, i), object=_identity(obj), effective=effective, backing=backing,
                        in_scene=obj.session_uid in scene_ids, in_view_layer=obj.session_uid in layer_ids)

        return dict(_page(matches, offset, limit, row), material=describe(mat), scope="FILE_OBJECT_SLOTS",
                    effective_objects=len(objects), effective_slots=effective_slots, data_slots=len(stored),
                    overridden=len(matches)-effective_slots)
    return read
