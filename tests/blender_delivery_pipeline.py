"""串联复测。在已有阵列前倒角，检查共享图集，核对求值投射与恢复后的实际像素。"""

import json
import os
from pathlib import Path
import sys


def setup(scene):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 32
    scene.cycles.device = "CPU"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    low = fixture.asset(scene, "Receiver", [(0, 0), (1, 0)])
    peer = fixture.asset(scene, "AtlasPeer", [(0, 0), (1, 0)])
    peer.location.y = 2
    high = fixture.asset(scene, "Channel", [(0, .35), (.25, .35), (.5, .1), (.75, .35), (1, .35)])
    other = bpy.data.objects.new("Unmodified", high.data)
    other.location.y = 4
    scene.collection.objects.link(other)
    for obj in (high, low):
        mod = obj.modifiers.new("Repeat", "ARRAY")
        mod.count = 2
        mod.use_relative_offset = False
        mod.use_constant_offset = True
        mod.constant_offset_displace = (1, 0, 0)
    low.modifiers[0].offset_u = .375
    mat = bpy.data.materials.new("SharedAtlas")
    image = bpy.data.images.new("Template", 32, 32, alpha=False)
    image.pixels[0] = .625
    tree = mat.node_tree
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    tree.nodes.active = node
    for obj, start, width in ((low, 0, .375), (peer, .5, .25)):
        obj.data.materials.append(mat)
        layer = obj.data.uv_layers.new(name="Atlas")
        for loop in obj.data.loops:
            x, y, _ = obj.data.vertices[loop.vertex_index].co
            layer.uv[loop.index].vector = (start+width*x, y)
    bpy.context.view_layer.objects.active = low
    low.select_set(True)
    bpy.context.view_layer.update()
    return low, peer, high, other, image


def changes(first, second):
    return [sum(first[i:i+3] != second[i:i+3]
                for y in range(32) for x in columns for i in [4*(y*32+x)])
            for columns in (range(12), range(12, 24), range(24, 32))]


def exercise(root, scene):
    low, peer, high, other, image = setup(scene)
    atlas = [low.session_uid, peer.session_uid]
    objects = [low, peer, high, other]
    ids = [obj.session_uid for obj in objects]

    def state():
        return (scene.session_uid, scene.frame_current, scene.frame_subframe, bpy.context.mode,
                bpy.context.active_object.session_uid, sorted(x.session_uid for x in bpy.context.selected_objects),
                [sorted((x.session_uid, x.users) for x in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)],
                list(image.pixels), [success(bt.modifiers(uid=i)) for i in ids],
                [[tuple(t.vector) for t in o.data.uv_layers["Atlas"].uv] for o in (low, peer)],
                success(bt.delivery_check(object_uids=ids, timeout=60))["report_digest"])

    def cross(source="EVALUATED"):
        row = success(bt.uv_overlaps(object_uids=atlas, layer="Atlas", source=source))
        check(row["complete"] and row["scope"] == "CROSS_OBJECTS", row)
        return row

    def plan(name):
        row = success(bt.plan_bake_execution(object_uid=low.session_uid, output_dir=str(root),
                                              uv_layer="Atlas", filenames=[name], bake_type="NORMAL",
                                              geometry_source="EVALUATED", source_uids=[high.session_uid],
                                              cage_extrusion=.5, max_ray_distance=1., timeout=90))
        check(row["ready"], row)
        return json.loads(json.dumps(row, allow_nan=False))

    def render(label):
        original = state()
        check(cross()["status"] == "PASS", "atlas must be clear")
        request = plan(label+".png")
        stack = request["report"]["projection"]["evaluated"]
        check([item["uid"] for item in stack] == [low.session_uid, high.session_uid], stack)
        counts = [item["evaluated"]["triangles"] for item in stack]
        measured = [success(bt.mesh(uid=obj.session_uid, source="EVALUATED", fields=["triangles"]))
                    ["triangles"] for obj in (low, high)]
        check(counts == measured and original == state(), "source or preflight changed")
        result = success(bt.bake(plan=request, timeout=120))
        check(result["restored"] and result["delivered"] == [label+".png"], result)
        pixels = fixture.pixels(root/(label+".png"))
        check(original == state(), "bake did not preserve pending edits")
        return pixels, counts

    baseline = state()
    raw = cross("ORIGINAL")
    evaluated = cross()
    check(raw["status"] == "PASS" and evaluated["unexpected"] == 1, evaluated)
    check({p[0] for p in evaluated["items"][0]["islands"]} == set(atlas), "wrong atlas pair")
    move = success(bt.plan_uv_transform(uid=peer.session_uid, layer="Atlas", islands=[0],
                                         translate=(.25, 0), check_overlaps=True))
    check(move["ready"], move)
    shifted = success(bt.model(plan=move, keep=True, timeout=60))
    try:
        clear = cross()
        check(clear["status"] == "PASS" and clear["total"] == 0, clear)
        unmodified = state()
        before, counts = render("before")
        stale = plan("stale.png")
        edge, = [e.index for e in high.data.edges if set(e.vertices) == {4, 5}]
        bevel = success(bt.plan_bevel(uid=high.session_uid, width=.16, segments=3, edge_indices=[edge],
                                      stack_position="FIRST"))
        check(bevel["ready"], bevel)
        held = success(bt.model(plan=bevel, keep=True, timeout=60))
        try:
            check(high.data != other.data and [m.type for m in high.modifiers] == ["BEVEL", "ARRAY"],
                  "shared high mesh or insertion order")
            failure(bt.bake(plan=stale, timeout=90), "STALE_PLAN")
            check(not (root/"stale.png").exists(), "stale plan wrote output")
            after, beveled = render("beveled")
            delta = changes(before, after)
            check(counts == [4, 16] and beveled[0] == 4 and beveled[1] > 16, beveled)
            check(min(delta[:2]) > 0 and delta[2] == 0, delta)
        finally:
            check(success(bt.restore_model(token=held["recovery"], timeout=60))["restored"], "bevel restore")
        check(unmodified == state() and high.data == other.data, "shared data restore")
        restored, final = render("restored")
        check(restored == before and counts == final, "normal map did not return to baseline")
    finally:
        check(success(bt.restore_model(token=shifted["recovery"], timeout=60))["restored"], "UV restore")
    check(state() == baseline and cross() == evaluated, "source or cross-object UV not restored")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                cross_pairs=[raw["total"], evaluated["total"], clear["total"], cross()["total"]],
                triangles=[counts, beveled, final], changed_pixels=delta,
                restored_pixels=changes(before, restored), stale=True, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    from blender_phase_one import check, destination, failure, success
    import BlenderTools as bt
    import blender_projection as fixture
    fixture.bpy, fixture.check = bpy, check
    root = destination(__file__)
    original = bpy.context.scene
    temp = bpy.data.scenes.new("EvaluatedAtlas")
    bpy.context.window.scene = temp
    try:
        report = exercise(root, temp)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "factory context")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False)
