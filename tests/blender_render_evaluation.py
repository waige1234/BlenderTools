"""同时量取同一帧的视口几何、真实渲染依赖图及 Cycles 图像。仅供工厂后台复测。"""

import json
import os
from pathlib import Path
import sys


def measure(scene, obj, name):
    uid = obj.session_uid
    bpy.context.view_layer.update()
    view = success(bt.mesh(uid=uid, source="EVALUATED", fields=["triangles"]))["triangles"]
    plan = success(bt.plan_bevel(uid=uid, width=.05, stack_position=0, edge_indices=[0]))
    check(plan["ready"], plan)
    observed = []

    def capture(scene, graph):
        if graph is not None and graph.mode == "RENDER":
            observed.append(len(obj.evaluated_get(graph).data.loop_triangles))

    handlers = bpy.app.handlers.frame_change_post
    handlers.append(capture)
    try:
        pixels = fixture.frame(scene, name)
    finally:
        handlers.remove(capture)
    check(observed and len(set(observed)) == 1, (name, observed))
    return dict(view=view, render=observed[0], warnings=plan["render_warnings"],
                file=digest(root/name/"main.png")), pixels


def run():
    c = bpy.context
    scene, obj = c.scene, c.active_object
    check(c.mode == "OBJECT" and obj.type == "MESH" and len(c.selected_objects) == 1
          and obj.data.users == 1 and not obj.modifiers and len(obj.data.polygons) == 6, "factory mesh")
    fixture.studio(scene, obj.data)
    sub = obj.modifiers.new("Surface", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 1
    handlers = tuple(bpy.app.handlers.frame_change_post)
    rows = {}
    rows["matched"], before = measure(scene, obj, "matched")
    try:
        sub.render_levels = 2
        rows["levels"], higher = measure(scene, obj, "levels")
        sub.render_levels = 1
        sub.show_render = False
        rows["visibility"], flat = measure(scene, obj, "visibility")
    finally:
        sub.show_render = True
        sub.render_levels = 1
        c.view_layer.update()
    rows["restored"], restored = measure(scene, obj, "restored")
    check(before == restored and tuple(bpy.app.handlers.frame_change_post) == handlers, "restoration")
    for label, count in zip(rows, (48, 192, 12, 48), strict=True):
        check(rows[label]["view"] == 48 and rows[label]["render"] == count, rows)
    check(rows["levels"]["warnings"] and rows["visibility"]["warnings"], rows)

    def delta(other):
        return sum(before[i:i+4] != other[i:i+4] for i in range(0, len(before), 4))

    changes = [delta(img) for img in (higher, flat, restored)]
    check(changes[0] > 0 and changes[1] > 0 and changes[2] == 0, changes)
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), rows=rows,
                changed_pixels=changes, restored=True)


if __name__ == "__main__":
    import bpy

    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    import blender_edge_bevel as fixture
    from blender_phase_one import check, destination, digest, success

    root = destination(__file__)
    fixture.bpy, fixture.bt, fixture.check, fixture.success, fixture.root = bpy, bt, check, success, root
    data = run()
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(data, stream, allow_nan=False, indent=2)
