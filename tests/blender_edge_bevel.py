"""独立工厂场景核对局部倒角、原有权重和共享网格的恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def geometry(obj):
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    return [tuple(v.co) for v in mesh.vertices], len(mesh.polygons)


def studio(scene, source):
    render = scene.render
    render.engine = "CYCLES"
    render.resolution_x = render.resolution_y = 192
    render.resolution_percentage = 100
    render.film_transparent = True
    render.dither_intensity = 0.0
    render.use_compositing = render.use_sequencer = False
    render.image_settings.file_format = "PNG"
    render.image_settings.color_mode = "RGBA"
    render.image_settings.color_depth = "8"
    cycles = scene.cycles
    cycles.device = "CPU"
    cycles.max_bounces = 0
    cycles.samples = 8
    cycles.use_adaptive_sampling = cycles.use_denoising = False
    cycles.seed = 11
    scene.world = None
    camera = scene.camera
    camera.location = (-4.0, 0.0, -4.0)
    camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 4.0
    light = next(o for o in scene.objects if o.type == "LIGHT")
    light.data.type = "SUN"
    light.rotation_euler = (3.14159265, 0.0, 0.0)
    light.data.angle = 0.0
    light.data.energy = 2.0
    material = bpy.data.materials.new("Surface")
    if material.node_tree is None:
        material.use_nodes = True
    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    shader.inputs["Base Color"].default_value = (0.18, 0.20, 0.30, 1.0)
    shader.inputs["Metallic"].default_value = 0.5
    shader.inputs["Roughness"].default_value = 0.2
    source.materials.clear()
    source.materials.append(material)


def frame(scene, name):
    p = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(root/name), timeout=120))
    check(p["ready"], p)
    check(success(bt.render_still(plan=p, timeout=120))["restored"], name)
    image = bpy.data.images.load(str(root/name/"main.png"), check_existing=False)
    try:
        check(tuple(image.size) == (192, 192), image.size)
        return tuple(image.pixels)
    finally:
        bpy.data.images.remove(image, do_unlink=False)


def compare(before, after, restored):
    check(before == restored, "pixels after recovery")
    center = [4*(192*y+x) for y in range(87, 105) for x in range(52, 140)]
    sharp = [4*(192*y+x) for y in range(192) if 59 <= abs(y+0.5-96) <= 76 for x in range(52, 140)]
    def changed(i):
        return before[i:i+4] != after[i:i+4]

    def peak(pixels):
        return max(sum(pixels[i:i+3])/3 for i in center)

    metrics = dict(center_changed=sum(map(changed, center)), center_pixels=len(center),
                   sharp_changed=sum(map(changed, sharp)), sharp_pixels=len(sharp),
                   peak=[peak(before), peak(after), peak(restored)],
                   silhouette_changed=sum(a != b for a, b in zip(before[3::4], after[3::4])),
                   restored_changed=0)
    check(metrics["center_changed"] and peak(after) > peak(before), metrics)
    check(not metrics["sharp_changed"] and not metrics["silhouette_changed"], metrics)
    return metrics


def run():
    c = bpy.context
    target = c.active_object
    source = target.data
    check(c.mode == "OBJECT" and source.users == 1 and not target.modifiers, "factory cube")
    uid = target.session_uid
    check(success(bt.mesh(uid=uid))["vertices"] == 8, "factory cube")
    owner = target.copy()
    c.scene.collection.objects.link(owner)
    source.attributes.new("BT Bevel Edge", "FLOAT", "EDGE").data[0].value = 0.25
    source.attributes.new("bevel_weight_edge", "FLOAT", "EDGE").data[0].value = 0.5
    source.edges[0].use_seam = True
    owner.hide_render = True
    studio(c.scene, source)
    group = target.vertex_groups.new(name="Corner")
    group.add([0], 1.0, "REPLACE")
    c.view_layer.update()
    original, faces = geometry(target)
    edge = {e.index: set(e.vertices) for e in source.edges}
    selected = [i for i, pair in edge.items() if any(all(original[v][0] == original[v][2] == s
                                                         for v in pair) for s in (-1, 1))]
    check(len(selected) == 2, selected)
    before = frame(c.scene, "before")
    protected = set(range(8)).difference(*(edge[i] for i in selected))
    signature = snapshot(source).signature()
    context = state()
    args = dict(uid=uid, width=0.2, edge_indices=selected)
    plan = success(bt.plan_bevel(**args))
    check(plan["ready"] and plan["shared"] and plan["change"]["edge_count"] == 2, plan)
    check(plan["change"]["edge_weight"] != "BT Bevel Edge", "attribute collision")
    check(state() == context, "preflight wrote to scene")
    failure(bt.plan_bevel(uid=uid, width=0.2, edge_indices=[len(source.edges)]), "INDEX_OUT_OF_RANGE")
    source.attributes["BT Bevel Edge"].data[0].value = 0.75
    failure(bt.model(plan=plan, keep=True), "STALE_PLAN")
    source.attributes["BT Bevel Edge"].data[0].value = 0.25
    with patch.object(bt._changes, "_configure", side_effect=RuntimeError("test partial modifier")):
        interrupted = bt.model(plan=plan, keep=True)
    failure(interrupted, "CHANGE_FAILED")
    check(interrupted["error"]["details"]["restored"] and state() == context and not target.modifiers,
          "partial modifier compensation")
    preview = success(bt.model(plan=json.loads(json.dumps(plan))))
    check(preview["restored"] and preview["attributes_verified"] and preview["geometry_changed"], preview)
    check(state() == context and snapshot(source).signature() == signature, "preview restore")
    kept = success(bt.model(plan=plan, keep=True))
    check(kept["after"] == preview["after"] and kept["geometry_changed"], kept)
    token = kept["recovery"]
    bevel = frame(c.scene, "bevel")
    check(target.data != source and owner.data == source and geometry(owner) == (original, faces), "peer")
    check(snapshot(source).signature() == signature, "source attributes")
    new = target.data
    weights = new.attributes[kept["edge_weight"]]
    check([x.value for x in weights.data] == [float(i in selected) for i in edge], "edge weights")
    mod = success(bt.modifiers(uid=uid))["items"][0]["settings"]
    check(mod["limit_method"] == "WEIGHT" and mod["edge_weight"] == weights.name, "modifier")
    check(kept["attributes_verified"], "copied attributes")
    issues = {}
    for mode in ("ORIGINAL", "EVALUATED"):
        fields = ["short_edges", "degenerate_faces"]
        rows = success(bt.topology(uid=uid, source=mode, fields=fields))
        issues[mode] = {k: rows[k]["count"] for k in fields}
        check(not any(issues[mode].values()), issues[mode])
    actual, bevel_faces = geometry(target)
    remaining = {i for i, p in enumerate(original) if p in actual}
    check(remaining == protected and bevel_faces > faces, "wrong corners changed")
    protected_edges = {frozenset(original[i] for i in e) for e in edge.values() if e <= protected}
    evaluated = target.evaluated_get(c.evaluated_depsgraph_get()).data
    actual_edges = {frozenset(actual[i] for i in e.vertices) for e in evaluated.edges}
    check(protected_edges and protected_edges <= actual_edges, "unselected opposite edges")
    blocked = success(bt.plan_bevel(**args, name="Other"))
    check(not blocked["ready"] and "EXISTING_MODIFIERS" in blocked["blockers"], "stack guard")
    failure(bt.model(plan=blocked, keep=True), "BEVEL_BLOCKED")
    weights.data[selected[0]].value = 0.5
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(target.data == new and weights.data[selected[0]].value == 0.5, "lost edit")
    weights.data[selected[0]].value = 1.0
    target.modifiers[0].width = 0.45
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    target.modifiers[0].width = 0.2
    source.attributes["BT Bevel Edge"].data[0].value = 0.75
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(target.data == new and owner.data == source and source.attributes["BT Bevel Edge"].data[0].value == 0.75,
          "original edited by peer")
    source.attributes["BT Bevel Edge"].data[0].value = 0.25
    success(bt.restore_model(token=token))
    failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    check(state() == context and geometry(target) == (original, faces) and
          snapshot(source).signature() == signature and not target.modifiers, "retained restore")
    pixels = compare(before, bevel, frame(c.scene, "restored"))
    all_edges = success(bt.model(plan=success(bt.plan_bevel(uid=uid, width=0.2))))
    check(all_edges["after"]["polygons"] > bevel_faces and state() == context, "all edges")
    return dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                selected=selected, retained_corners=sorted(remaining), retained_edges=len(protected_edges),
                faces=[faces, bevel_faces, all_edges["after"]["polygons"]], vertices=[len(original), len(actual)],
                partial_restored=True, preview_restored=True, conflicts=3, stale=True,
                source_verified=True, restored=True, pixels=pixels, issues=issues)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
    import BlenderTools as bt
    from BlenderTools._mesh_data import snapshot
    from blender_phase_one import check, destination, failure, snapshot as state, success
    root = destination(__file__)
    result = run()
    with (root / "receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
    print(result)
