"""独立对象、网格、材质、图像的建立、身份核对和逆序清理。"""

from . import _bake_state as state
from ._core import QueryError, checked
from ._materials import resolve
from ._plans import digest
from ._queries import _host, _uid


def _own(record, kind, block):
    record["owned"][kind].append((_uid(block), block.as_pointer()))
    return block


def _blocks(record, bpy, kind):
    blocks = getattr(bpy.data, kind)
    result = []
    for uid, ptr in record["owned"][kind]:
        block = resolve(blocks, uid, kind)
        if block.as_pointer() != ptr:
            raise QueryError("IDENTITY_MISMATCH", "临时数据身份改变")
        result.append(block)
    return result


def targets(record, bpy):
    return _blocks(record, bpy, "images")


def guard(record):
    bpy, scene, layer = _host()
    obj, = _blocks(record, bpy, "objects")
    mesh, = _blocks(record, bpy, "meshes")
    if (obj.data != mesh or obj.users != 1 or scene.collection.objects.get(obj.name) != obj
            or state.selection() != [_uid(obj), [_uid(obj)]]):
        raise QueryError("CHANGE_MISMATCH", "副本归属、选择或活动对象变化")
    mats = _blocks(record, bpy, "materials")
    images = targets(record, bpy)
    return digest((state.source(record["uid"]), state._object(obj),
                   [state._material(mat) for mat in mats],
                   [(im.name, im.users, im.filepath, im.colorspace_settings.name,
                     im.source, list(im.size)) for im in images]))


def create(record, plan):
    bpy, scene, layer = _host()
    original = resolve(scene.objects, record["uid"], "OBJECT")
    temp = _own(record, "objects", original.copy())
    mesh = _own(record, "meshes", original.data.copy())
    temp.data = mesh
    scene.collection.objects.link(temp)
    images = {}
    for data in checked(plan["report"]["images"]):
        image = _own(record, "images", bpy.data.images.new("BT_Bake", *data["size"], alpha=False))
        images[data["uid"]] = image
    for i, slot in enumerate(checked(original.material_slots)):
        mat = _own(record, "materials", slot.material.copy())
        tree = mat.node_tree
        state._require(mat != slot.material and tree != slot.material.node_tree, "CHANGE_MISMATCH")
        row = plan["report"]["slots"]["items"][i]
        node = tree.nodes[row["node"]]
        node.image = images[_uid(node.image)]
        tree.nodes.active = node
        temp.material_slots[i].material = mat
        if slot.link == "OBJECT":
            mesh.materials[i] = mat
        if temp.material_slots[i].material != mat or node.image != images[row["image_uid"]]:
            raise QueryError("CHANGE_MISMATCH", "材质未独立")
    original.select_set(False)
    temp.select_set(True)
    layer.objects.active = temp
    layer.update()
    record["expected"] = guard(record)
    if state.source(record["uid"]) != record["source"]:
        raise QueryError("SOURCE_CHANGED", "创建副本时原始数据发生变化")
    if not bpy.ops.object.bake.poll() or bpy.app.is_job_running("OBJECT_BAKE"):
        raise QueryError("BAKE_CONTEXT", "宿主不能开始烘焙")
    return _uid(temp)


def verify(record):
    if guard(record) != record["expected"]:
        raise QueryError("CHANGE_MISMATCH", "源、材质、选择或临时副本已改变")


def restore(record):
    bpy, scene, layer = _host()
    try:
        if bpy.app.is_job_running("OBJECT_BAKE") or bpy.app.is_job_running("RENDER"):
            raise QueryError("BUSY", "宿主任务仍在运行")
        if "expected" in record:
            verify(record)
        original = resolve(scene.objects, record["uid"], "OBJECT")
        objects = _blocks(record, bpy, "objects")
        meshes = _blocks(record, bpy, "meshes")
        mats = _blocks(record, bpy, "materials")
        images = targets(record, bpy)
    except (Exception, KeyboardInterrupt) as error:
        raise QueryError("RESTORE_CONFLICT", "现场已变化，保留副本，请先核对来源与使用者",
                         restored=False, recovery_started=False) from error

    try:
        for obj in objects:
            if scene.collection.objects.get(obj.name) == obj:
                obj.select_set(False)
                scene.collection.objects.unlink(obj)
            state._require(obj.users == 0)
            bpy.data.objects.remove(obj, do_unlink=False)
        original.select_set(True)
        layer.objects.active = original
        for collection, blocks in ((bpy.data.meshes, meshes), (bpy.data.materials, mats), (bpy.data.images, images)):
            for block in blocks:
                state._require(block.users == 0)
                collection.remove(block, do_unlink=False)
        layer.update()
        state._require(state.selection() == record["selection"] and state.source(record["uid"]) == record["source"])
    except (Exception, KeyboardInterrupt) as error:
        raise QueryError("RESTORE_FAILED", "已开始清场，无法确认原始状态，请人工核对",
                         restored=False, recovery_started=True) from error
