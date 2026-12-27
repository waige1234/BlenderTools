"""独立后台验证纹理实例、局部打包副本及失效保护。"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


@contextmanager
def substitute(path, expected, temporary=None):
    """仅移除本次合成、指纹匹配的单图。遇到未知文件绝不覆盖。"""
    def remove(content):
        check(not path.is_symlink() and path.is_file() and path.read_bytes() == content, "file conflict")
        path.unlink()

    def create(content):
        with path.open("xb") as f:
            f.write(content)

    remove(expected)
    try:
        if temporary is not None:
            create(temporary)
        yield
    finally:
        if temporary is not None:
            remove(temporary)
        create(expected)


def probe(root, scene):
    mat, owners, trees, images = fx.setup(root, scene)
    blue, gray, green = images
    green.pack()
    inner = trees[2]
    left, right = owners
    slot = left.material_slots[0]
    name = fx.single(inner, "TEX_IMAGE").name
    args = dict(uid=left.session_uid, slot=0, path=["A", "Inner"], material_uid=mat.session_uid,
                node=name, image_uid=blue.session_uid)
    blue_bytes, gray_bytes = png((0, 0, 255)), png((128, 128, 128))
    events, frames = {}, []

    def state():
        c = bpy.context
        return dict(graph=base.graph(trees), nodes=len(bpy.data.node_groups), materials=len(bpy.data.materials),
                    images=sorted((i.session_uid, i.users, i.colorspace_settings.name, i.is_dirty)
                                  for i in bpy.data.images if i.type == "IMAGE"),
                    slots=[(o.material_slots[0].link, o.material_slots[0].material.session_uid) for o in owners],
                    active=getattr(c.active_object, "session_uid", None), selected=[o.session_uid for o in c.selected_objects],
                    frame=c.scene.frame_current, mode=c.mode)

    def unchanged():
        check(state() == initial and not changes._pending, "baseline or retained copies")

    def rejected(label, reply, code="RESTORE_CONFLICT"):
        failure(reply, code)
        events[label] = reply["error"]
        if code == "RESTORE_CONFLICT":
            check(not events[label]["details"]["recovery_started"], reply)

    def plan(donor=None, space=None):
        kw = dict(args, replacement_uid=donor.session_uid if donor else None, color_space=space)
        def inspect():
            return state(), bpy.data.is_dirty, [i.has_data for i in images]
        start = inspect()
        result = success(bt.plan_texture_edit(**kw))
        steps = [dict(tool="plan_texture_edit", args=kw), dict(tool="texture_dependencies",
                 args=dict(material_uid=mat.session_uid, check_files=True, limit=1))]
        batch = bt.batch(steps)
        check(batch["ok"] and batch["results"][0]["data"] == result and start == inspect(), "preflight wrote data")
        check(result["before"]["instances"] == 2 and result["copies"] == 4, result)
        return json.loads(json.dumps(result))

    def active_image():
        outer = slot.material.node_tree.nodes["A"].node_tree
        return outer.nodes["Inner"].node_tree.nodes[name].image

    def capture(label, change=None):
        bpy.context.view_layer.update()
        current = slot.material
        check(left.data.materials[0] == right.material_slots[0].material == mat and
              current.node_tree.nodes["B"].node_tree == trees[1] and inner.nodes[name].image == blue, "scope")
        image = active_image()
        if change:
            check(image != blue and image != gray and image != green and image.users == 1 and
                  change["after"]["source"]["image_uid"] == image.session_uid, "not independent")
        baseline = state(), [i.has_data for i in images], bpy.data.is_dirty
        row = success(bt.texture_dependencies(material_uid=current.session_uid, check_files=True,
                                              expected_space="sRGB"))
        users = success(bt.texture_dependencies(image_uid=blue.session_uid, check_files=True))
        page = success(bt.texture_dependencies(image_uid=blue.session_uid, offset=1, limit=1, check_files=True))
        check(page["items"] == users["items"][1:2], "reverse paging")
        check(baseline == (state(), [i.has_data for i in images], bpy.data.is_dirty), "query changed image cache")
        picture = base.frame(scene, root, "render-"+label)
        result = dict(state=state(), textures=row, blue=users, original=mat.session_uid,
                      active=current.session_uid, after=change["after"] if change else None, **picture)
        with (root/(label+".json")).open("x", encoding="utf8") as f:
            json.dump(result, f, allow_nan=False)
        frames.append(label)

    def keep(p):
        return success(bt.model(plan=p, keep=True))

    def undo(change):
        result = success(bt.restore_model(token=change["recovery"]))
        check(result["restored"], result)
        unchanged()

    bpy.context.view_layer.update()
    initial = state()
    p = plan(gray)
    check(p["before"]["source"]["users"] == 1 and p["before"]["connection"] == "OUTPUT", "source")
    capture("before")
    rejected("space", bt.plan_texture_edit(**args, color_space="BT_not_a_space"), "COLOR_SPACE")
    rejected("identity", bt.plan_texture_edit(**dict(args, image_uid=gray.session_uid)), "IDENTITY_MISMATCH")
    with substitute(root/"gray.png", gray_bytes, png((32, 32, 32))):
        rejected("stale", bt.model(plan=p, keep=True), "STALE_PLAN")
    with substitute(root/"gray.png", gray_bytes):
        rejected("missing_donor", bt.plan_texture_edit(**args, replacement_uid=gray.session_uid), "IMAGE_UNAVAILABLE")
    unchanged()
    # 元数据和文件指纹均可读，但内容不能解码。只允许动本次创建的副本。
    with substitute(root/"gray.png", gray_bytes, b"BT Invalid PNG"):
        rejected("decode", bt.model(plan=plan(gray), keep=True), "DECODE_FAILED")
        check(events["decode"]["details"]["restored"], events)
    unchanged()
    preview = success(bt.model(plan=p))
    check(preview["restored"] and not preview["recovery"], preview)
    with patch.object(edit, "_verify", side_effect=KeyboardInterrupt):
        rejected("interrupt", bt.model(plan=p, keep=True), "CANCELLED")
    check(events["interrupt"]["details"]["restored"], events)
    unchanged()
    capture("cancelled")
    change = keep(plan())
    capture("isolate", change)
    undo(change)
    change = keep(p)
    token = change["recovery"]
    capture("gray", change)
    duplicate = active_image()
    with substitute(root/"gray.png", gray_bytes, png((32, 32, 32))):
        rejected("changed_bytes", bt.restore_model(token=token))
        check((root/"gray.png").read_bytes() == png((32, 32, 32)), "overwrote donor")
        capture("disk", change)
    with substitute(root/"gray.png", gray_bytes):
        rejected("lost_donor", bt.restore_model(token=token))
        check(not (root/"gray.png").exists(), "recreated donor")
        capture("offline", change)
    with substitute(root/"blue.png", blue_bytes, png((255, 0, 0))):
        rejected("original_file", bt.restore_model(token=token))
    duplicate.colorspace_settings.name = "Non-Color"
    rejected("copy_space", bt.restore_model(token=token))
    check(duplicate.colorspace_settings.name == "Non-Color", "lost color setting")
    capture("external", change)
    duplicate.colorspace_settings.name = "sRGB"
    gray.colorspace_settings.name = "Non-Color"
    rejected("donor_space", bt.restore_model(token=token))
    check(gray.colorspace_settings.name == "Non-Color", "lost donor setting")
    gray.colorspace_settings.name = "sRGB"
    extra = bpy.data.node_groups.new("BT_Observer", "ShaderNodeTree")
    ref = extra.nodes.new("ShaderNodeTexImage")
    ref.image = duplicate
    rejected("new_user", bt.restore_model(token=token))
    check(ref.image == duplicate and duplicate.users == 2 and not extra.users, "new user lost")
    bpy.data.node_groups.remove(extra, do_unlink=False)
    duplicate["BT_marker"] = "external"
    rejected("custom", bt.restore_model(token=token))
    check(duplicate["BT_marker"] == "external", "lost custom field")
    del duplicate["BT_marker"]
    duplicate.pixels[0] = .125
    duplicate.update()
    check(duplicate.is_dirty, "no pixel change")
    rejected("dirty", bt.restore_model(token=token))
    check(duplicate.is_dirty and active_image() == duplicate, "dirty pixels discarded")
    # 只撤回测试自身在打包副本上注入的像素改动。
    duplicate.reload()
    capture("confirmed", change)
    undo(change)
    rejected("consumed", bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    capture("restored")
    change = keep(plan(gray, "Non-Color"))
    check(gray.colorspace_settings.name == "sRGB" and active_image().colorspace_settings.is_data, "color isolation")
    capture("linear", change)
    undo(change)
    with substitute(root/"green.png", png((0, 255, 0)), png((255, 0, 0))):
        change = keep(plan(green))
        capture("packed_priority", change)
        undo(change)
    with substitute(root/"green.png", png((0, 255, 0))):
        change = keep(plan(green))
        capture("packed", change)
        undo(change)
    check(list(blue.pixels[:3]) == [0., 0., 1.], "cache original")
    with substitute(root/"blue.png", blue_bytes):
        capture("missing")
        rejected("self_missing", bt.plan_texture_edit(**args), "IMAGE_UNAVAILABLE")
        repair = plan(green)
        check(repair["before"]["source"]["status"] == "MISSING", "expected missing")
        change = keep(repair)
        capture("repair", change)
        undo(change)
        check(not (root/"blue.png").exists(), "undo created a file")
        capture("unrepaired")
    blue.reload()
    capture("after")
    unchanged()
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                frames=frames, events=events, plan=p, preview=preview, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, success
    from tools.run_image_exchange_test import png
    import BlenderTools as bt
    from BlenderTools import _changes as changes, _material_edit as edit
    import blender_materials as fx
    import blender_node_prerequisites as base
    fx.bpy, fx.base, fx.png = bpy, base, png
    base.bpy, base.check, base.digest = bpy, check, digest
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_TextureEdit")
    bpy.context.window.scene = scene
    try:
        result = probe(root, scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
