"""工厂后台用四块 UDIM 对照两对象、两条组路径和八个着色采样点。"""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def setup(root, scene):
    mat, owners, trees, images = fx.setup(root, scene)
    scene.render.dither_intensity = 0
    for n, rgb in COLORS.items():
        with (root/f"Tiles.{n}.png").open("xb") as f:
            f.write(png(rgb))
    image = bpy.data.images.load(str(root/"Tiles.1001.png"), check_existing=False)
    image.source = "TILED"
    image.filepath = str(root/"Tiles.<UDIM>.png")
    for n in COLORS:
        if n not in {t.number for t in image.tiles}:
            image.tiles.new(n)
    image.reload()
    image.tiles[2].label = "Upper left"
    packed = image.copy()
    packed.pack()
    node = fx.single(trees[2], "TEX_IMAGE")
    node.image = image
    node.interpolation = "Closest"
    for obj in owners:
        uv = obj.data.uv_layers.new()
        for index, value in enumerate(((0, 0), (2, 0), (2, 2), (0, 2))):
            uv.uv[index].vector = value
        obj.data.update()
    bpy.context.view_layer.update()
    return mat, owners, trees, node, image, packed, images[2]


def sample(scene, root, label):
    picture = base.frame(scene, root, "render-"+label)
    readback = bpy.data.images.load(str(root/("render-"+label+".png")), check_existing=False)
    try:
        pixels = list(readback.pixels)
        samples = []
        for x in (4, 20):
            side = {}
            for n in COLORS:
                v, u = divmod(n-1001, 10)
                index = 4*((4+8*v)*32 + x+8*u)
                side[str(n)] = pixels[index:index+3]
            samples.append(side)
        return dict(samples=samples, sha256=picture["sha256"])
    finally:
        check(not readback.users, "readback has users")
        bpy.data.images.remove(readback, do_unlink=False)


def probe(root, scene):
    mat, owners, trees, node, tiles, packed, green = setup(root, scene)
    left, right = owners
    slot = left.material_slots[0]
    args = dict(uid=left.session_uid, slot=0, material_uid=mat.session_uid, path=["A", "Inner"],
                node=node.name, image_uid=tiles.session_uid, tile=1002, replacement_uid=green.session_uid,
                required_tiles=list(COLORS))
    frames, events = [], {}
    temp = Path(tempfile.gettempdir())
    initial_temp = set(temp.glob("bt-udim-*"))

    def current():
        outer = slot.material.node_tree.nodes["A"].node_tree
        return outer.nodes["Inner"].node_tree.nodes[node.name].image

    def state():
        c = bpy.context
        return dict(graph=base.graph(trees), groups=len(bpy.data.node_groups), materials=len(bpy.data.materials),
                    images=sorted((i.session_uid, i.users, i.is_dirty) for i in bpy.data.images if i.type == "IMAGE"),
                    slots=[(o.material_slots[0].link, o.material_slots[0].material.session_uid) for o in owners],
                    active=getattr(c.active_object, "session_uid", None), selected=[o.session_uid for o in c.selected_objects],
                    frame=c.scene.frame_current, mode=c.mode, tile=tiles.tiles.active_index)

    def unchanged():
        check(state() == initial and not changes._pending and current() == tiles, "baseline mismatch")
        check(set(temp.glob("bt-udim-*")) == initial_temp, "temporary tiles leaked")

    def reject(label, response, code="RESTORE_CONFLICT"):
        failure(response, code)
        events[label] = response["error"]
        if code == "RESTORE_CONFLICT":
            check(not events[label]["details"]["recovery_started"], response)

    def plan(**kwargs):
        data = dict(args, **kwargs)
        def signature():
            return state(), bpy.data.is_dirty, [i.has_data for i in (tiles, packed, green)]
        start = signature()
        result = success(bt.plan_udim_edit(**data))
        batch = bt.batch([dict(tool="plan_udim_edit", args=data), dict(tool="udim_tiles",
                          args=dict(image_uid=data["image_uid"], check_files=True, limit=1))])
        check(batch["ok"] and result == batch["results"][0]["data"] and signature() == start, "plan changed state")
        return json.loads(json.dumps(result))

    def capture(label, change=None):
        bpy.context.view_layer.update()
        image = current()
        check(left.data.materials[0] == right.material_slots[0].material == mat and
              slot.material.node_tree.nodes["B"].node_tree == trees[1], "changed other users")
        def scan(im):
            start = im.tiles.active_index, im.has_data, im.is_dirty
            kw = dict(image_uid=im.session_uid, check_files=True, required_tiles=list(COLORS))
            full = success(bt.udim_tiles(**kw))
            last = success(bt.udim_tiles(**kw, offset=2, limit=2))
            check(last["items"] == full["items"][2:] and last["next_offset"] is None, "paging")
            check(start == (im.tiles.active_index, im.has_data, im.is_dirty), "tile query mutated cache")
            return full
        if change:
            check(image not in (tiles, packed, green) and image.users == 1 and
                  change["after"]["source"]["image_uid"] == image.session_uid, "not isolated")
            check(image.filepath.startswith("//BT_UDIM_") and
                  all(p.filepath.startswith("//BT_UDIM_") for p in image.packed_files), "unsafe packed path")
        check(set(temp.glob("bt-udim-*")) == initial_temp, "staging not released")
        item = dict(state=state(), left=scan(image), right=scan(node.image),
                    hashes={p.tile_number: sha256(p.packed_file.data).hexdigest() for p in image.packed_files},
                    after=change["after"] if change else None, **sample(scene, root, label))
        with (root/(label+".json")).open("x", encoding="utf8") as f:
            json.dump(item, f, allow_nan=False)
        frames.append(label)

    def keep(p):
        return success(bt.model(plan=p, keep=True))

    def undo(change):
        check(success(bt.restore_model(token=change["recovery"]))["restored"], "restore")

    def path(n):
        return root/f"Tiles.{n}.png"

    initial = state()
    p = plan()
    check(p["change"] == "REPLACE_TILE" and p["before"]["instances"] == 2 and p["copies"] == 4, p)
    capture("before")
    gap = success(bt.udim_tiles(image_uid=tiles.session_uid, required_tiles=[1003], check_files=True))
    check(gap["counts"] == {"UNDECLARED": 1, "EXISTS": 4} and not gap["complete"], gap)
    reject("required", bt.plan_udim_edit(**dict(args, required_tiles=[1003])), "INCOMPLETE_UDIM")
    reject("unknown", bt.plan_udim_edit(**dict(args, tile=1003)), "UNDECLARED_TILE")
    green.colorspace_settings.name = "Non-Color"
    reject("color", bt.plan_udim_edit(**args), "IMAGE_SETTINGS")
    green.colorspace_settings.name = "sRGB"
    with substitute(path(1011), png(COLORS[1011])):
        reject("neighbor", bt.plan_udim_edit(**args), "INCOMPLETE_UDIM")
    with substitute(path(1012), png(COLORS[1012]), png((0, 0, 0))):
        reject("stale", bt.model(plan=p), "STALE_PLAN")
    with substitute(root/"green.png", png((0, 255, 0)), b"invalid image"):
        reject("decode", bt.model(plan=plan()), "DECODE_FAILED")
    unchanged()
    preview = success(bt.model(plan=p))
    check(preview["restored"] and not preview["recovery"], preview)
    with patch.object(edit, "_verify", side_effect=KeyboardInterrupt):
        reject("interrupt", bt.model(plan=p, keep=True), "CANCELLED")
    unchanged()
    capture("cancelled")
    isolation = plan(replacement_uid=None)
    check(isolation["change"] == "ISOLATE_UDIM", isolation)
    change = keep(isolation)
    capture("isolate", change)
    undo(change)
    unchanged()
    change = keep(p)
    capture("horizontal", change)
    token = change["recovery"]
    with substitute(path(1002), png(COLORS[1002]), png((255, 255, 255))):
        reject("target_file", bt.restore_model(token=token))
        check(path(1002).read_bytes() == png((255, 255, 255)), "overwrote target")
    with substitute(path(1011), png(COLORS[1011])):
        reject("neighbor_file", bt.restore_model(token=token))
        check(not path(1011).exists(), "recreated neighbor")
        capture("neighbor_missing", change)
    with substitute(root/"green.png", png((0, 255, 0)), png((255, 0, 0))):
        reject("donor", bt.restore_model(token=token))
    current().tiles[2].label = "Changed"
    reject("label", bt.restore_model(token=token))
    check(current().tiles[2].label == "Changed", "overwrote label")
    current().tiles[2].label = "Upper left"
    current().colorspace_settings.name = "Non-Color"
    reject("space", bt.restore_model(token=token))
    current().colorspace_settings.name = "sRGB"
    tiles.tiles[1].label = "Changed original"
    reject("original_label", bt.restore_model(token=token))
    check(tiles.tiles[1].label == "Changed original", "original label lost")
    tiles.tiles[1].label = ""
    extra = bpy.data.node_groups.new("BT_Observer", "ShaderNodeTree")
    other = extra.nodes.new("ShaderNodeTexImage")
    other.image = current()
    reject("new_user", bt.restore_model(token=token))
    check(other.image == current() and not extra.users, "lost new reference")
    bpy.data.node_groups.remove(extra, do_unlink=False)
    capture("confirmed", change)
    undo(change)
    reject("consumed", bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    unchanged()
    capture("restored")
    vertical = plan(tile=1011, replacement_uid=None, replacement_tile=1001)
    check(vertical["before"]["donor"]["tile"] == 1001, "wrong donor tile")
    change = keep(vertical)
    capture("vertical", change)
    undo(change)
    unchanged()
    with substitute(path(1012), png(COLORS[1012]), png((255, 255, 255))):
        change = keep(plan(replacement_uid=packed.session_uid, replacement_tile=1012))
        capture("packed_donor", change)
        undo(change)
    unchanged()
    with substitute(path(1002), png(COLORS[1002])):
        capture("missing")
        reject("self_missing", bt.plan_udim_edit(**dict(args, replacement_uid=None)), "INCOMPLETE_UDIM")
        repair = plan()
        check(repair["change"] == "REPAIR_TILE", repair)
        change = keep(repair)
        capture("repair", change)
        undo(change)
        unchanged()
        check(not path(1002).exists(), "restore wrote missing source")
        capture("unrepaired")
    node.image = packed
    with substitute(path(1001), png(COLORS[1001])):
        change = keep(plan(image_uid=packed.session_uid))
        capture("packed_original", change)
        undo(change)
        check(current() == packed and not path(1001).exists(), "packed restore")
    node.image = tiles
    capture("after")
    unchanged()
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                frames=frames, events=events, plan=p, preview=preview, restored=True, temp_clean=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, success
    from tools.run_image_exchange_test import png
    from tools.run_udim_test import COLORS
    import BlenderTools as bt
    from BlenderTools import _changes as changes, _material_edit as edit
    import blender_materials as fx
    import blender_node_prerequisites as base
    import blender_texture_edit as texture
    texture.check = check
    substitute = texture.substitute
    fx.bpy, fx.base, fx.png = bpy, base, png
    base.bpy, base.check, base.digest = bpy, check, digest
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_UDIM")
    bpy.context.window.scene = scene
    try:
        result = probe(root, scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
