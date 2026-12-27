"""第七阶段。仅在独立工厂后台验证四类只读设置与静帧效果。"""

import json
from math import pi
import os
from pathlib import Path
import sys


def environment(name, strength):
    world = bpy.data.worlds.new(name)
    bg = bm.single(world.node_tree, "BACKGROUND")
    bg.inputs["Color"].default_value = (.06, .14, .32, 1)
    bg.inputs["Strength"].default_value = strength
    return world, bg


def setup(scene):
    bm.camera(scene)
    cam, r = scene.camera, scene.render
    cam.location.z = 6
    cam.data.ortho_scale = 6
    other = bpy.data.objects.new("Perspective", bpy.data.cameras.new("Portrait"))
    scene.collection.objects.link(other)
    other.location.z = 6
    other.data.lens = 28
    r.resolution_x, r.resolution_y = 120, 80
    r.dither_intensity = 0
    r.image_settings.color_mode, r.image_settings.color_depth = "RGB", "8"
    r.use_compositing = r.use_sequencer = False
    c = scene.cycles
    c.samples, c.seed, c.use_adaptive_sampling, c.max_bounces = 16, 11, False, 2
    sun = bpy.data.objects.new("Key", bpy.data.lights.new("SharedSun", "SUN"))
    scene.collection.objects.link(sun)
    sun.data.energy, sun.data.angle = 1.2, 0
    sun.rotation_euler.y = pi/6
    world, bg = environment("Sky", 0)
    scene.world = world
    override, _ = environment("SkyOverride", .5)

    for name, x, color in (("Sphere", -1.7, (.04, .7, .66)), ("Box", 0, (.85, .21, .09)),
                           ("Pyramid", 1.7, (.94, .65, .15))):
        mesh = bpy.data.meshes.new(name)
        body = bmesh.new()
        try:
            if name == "Sphere":
                bmesh.ops.create_uvsphere(body, u_segments=32, v_segments=16, radius=.73)
                for face in body.faces:
                    face.smooth = True
            elif name == "Box":
                bmesh.ops.create_cube(body, size=1.26)
            else:
                bmesh.ops.create_cone(body, cap_ends=True, segments=5, radius1=.81, radius2=0, depth=1)
            body.to_mesh(mesh)
        finally:
            body.free()
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        obj.location.x = x
        obj.rotation_euler.z = -.22
        mat = bpy.data.materials.new(name)
        tree = mat.node_tree
        diffuse = tree.nodes.new("ShaderNodeBsdfDiffuse")
        diffuse.inputs["Color"].default_value = (*color, 1)
        tree.links.new(diffuse.outputs[0], bm.single(tree, "OUTPUT_MATERIAL").inputs["Surface"])
        mesh.materials.append(mat)

    # 引用同一盏太阳和同一台相机的数据，独立场景仅查配置，不渲染。
    alt = bpy.data.scenes.new("Control")
    alt.world = world
    for obj in (cam, sun):
        alt.collection.objects.link(obj.copy())
    blocked = bpy.data.collections.new("NoRender")
    alt.collection.children.link(blocked)
    blocked.hide_render = True
    for kind in ("SPOT", "AREA", "POINT"):
        blocked.objects.link(bpy.data.objects.new(kind, bpy.data.lights.new(kind, kind)))
    scene.view_layers[0].objects.active = sun
    bpy.context.view_layer.update()
    return cam, other, sun, bg, override, alt


def snapshot(scene):
    context = bpy.context
    uid = lambda x: x.session_uid if x else None
    r = scene.render
    return dict(scene=uid(context.scene), workspace=uid(context.workspace), layer=context.view_layer.name,
                mode=context.mode, active=uid(context.active_object), selected=[uid(x) for x in context.selected_objects],
                frame=[scene.frame_current, scene.frame_subframe], units=[scene.unit_settings.system,
                scene.unit_settings.scale_length], fps=[r.fps, r.fps_base], dirty=bpy.data.is_dirty,
                camera=uid(scene.camera), world=uid(scene.world), override=uid(context.view_layer.world_override),
                objects=sorted((uid(o), uid(o.data), o.data.users, o.hide_render, list(o.location), list(o.rotation_euler))
                               for o in scene.objects),
                data=[(uid(b), b.users) for seq in (bpy.data.cameras, bpy.data.lights, bpy.data.worlds,
                      bpy.data.node_groups, bpy.data.materials) for b in seq],
                cameras=[(d.lens, d.ortho_scale, d.clip_start, d.clip_end, d.shift_x) for d in bpy.data.cameras],
                lights=[(d.energy, list(d.color)) for d in bpy.data.lights],
                worlds=[(uid(w), bm.single(w.node_tree, "BACKGROUND").inputs["Strength"].default_value)
                        for w in bpy.data.worlds if w.node_tree and w.name.startswith("Sky")],
                output=[r.filepath, r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage,
                        r.use_compositing, r.use_sequencer, r.image_settings.file_format, r.image_settings.color_mode,
                        scene.cycles.samples, scene.view_settings.view_transform, scene.view_settings.exposure])


def inspect_scene(scene, root):
    before = snapshot(scene)
    names = sorted(root.iterdir())
    steps = [dict(tool=name, args={}) for name in ("cameras", "lights", "world_environment", "render_settings")]
    steps[-1]["args"] = dict(include_paths=True, check_files=True)
    reply = bt.batch(steps)
    check(reply["ok"] and reply["completed"] == 4, reply)
    rows = {step["tool"]: success(q) for step, q in zip(steps, reply["results"])}
    check(before == snapshot(scene) and names == sorted(root.iterdir()), "read side effects")
    return rows


def pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        check(not image.users, "image user")
        image.colorspace_settings.name = "Non-Color"
        width, height = image.size
        values = image.pixels[:]
        def sample(x, y):
            start = (y*width+x)*4
            return [round(v*255) for v in values[start:start+3]]
        return dict(size=[width, height], center=sample(width//2, height//2), sky=sample(1, 1), sha256=digest(path))
    finally:
        check(not image.users, "image still used")
        bpy.data.images.remove(image)


def probe(root, scene):
    empty = inspect_scene(scene, root)
    check(not empty["cameras"]["total"] and not empty["lights"]["total"] and
          not empty["world_environment"]["world"] and "NO_CAMERA" in empty["render_settings"]["risks"], "empty")
    cam, other, sun, bg, override, alt = setup(scene)
    ctrl = dict(scene_uid=alt.session_uid, layer=alt.view_layers[0].name)
    control = success(bt.lights(**ctrl))
    check(success(bt.lights(**ctrl, offset=1, limit=2))["items"] == control["items"][1:3], "light page")
    check(success(bt.cameras(limit=1))["next_offset"] == 1, "camera page")
    failure(bt.world_environment(layer="Missing"), "NOT_FOUND")
    failure(bt.cameras(scene_uid=cam.session_uid), "NOT_FOUND")
    tree = override.node_tree
    env = tree.nodes.new("ShaderNodeTexEnvironment")
    sky = tree.nodes.new("ShaderNodeTexSky")
    bg2 = bm.single(tree, "BACKGROUND")
    tree.links.new(env.outputs["Color"], bg2.inputs["Color"])
    alt.view_layers[0].world_override = override
    linked = success(bt.world_environment(**ctrl, check_files=True))
    tree.nodes.remove(env)
    tree.nodes.remove(sky)
    alt.view_layers[0].world_override = None
    alt.render.image_settings.color_management = "OVERRIDE"
    alt.render.image_settings.view_settings.exposure = -.5
    color_override = success(bt.render_settings(scene_uid=alt.session_uid))
    marker = scene.timeline_markers.new("Next", frame=20)
    marker.camera = other
    markers = success(bt.cameras())
    scene.timeline_markers.remove(marker)
    scene.camera = cam
    r, layer = scene.render, bpy.context.view_layer
    r.filepath = "//unresolved.png"
    relative = success(bt.render_settings(check_files=True, include_paths=True))
    layer.update()
    base = snapshot(scene)
    cases = {}
    events = []

    def run(name, *changes, interrupt=None):
        dest = root/(name+".png")
        check(not dest.exists() and dest.parent == root and not dest.is_symlink(), "occupied output")
        edits = [(r, "filepath", str(dest)), *changes]
        undo = []
        try:
            for obj, key, value in edits:
                old = getattr(obj, key)
                undo.append((obj, key, old.copy() if key == "color" else old))
                setattr(obj, key, value)
            layer.update()
            info = inspect_scene(scene, root)
            settings = info["render_settings"]
            check(settings["output"]["still"]["path"] == str(dest) and
                  settings["output"]["still"]["status"] == "MISSING" and not settings["risks"]
                  and not r.use_compositing and not r.use_sequencer and not dest.exists(), settings)
            check(str(root) not in str(success(bt.render_settings())), "full path leak")
            if interrupt:
                raise interrupt()
            check(bpy.ops.render.render.poll() and bpy.ops.render.render(write_still=True) == {"FINISHED"}, name)
            written = success(bt.render_settings(check_files=True))
            check(written["output"]["still"]["status"] == "EXISTS" and
                  "CHECK_STILL_PATH" in written["risks"], "missing file risk")
            cases[name] = dict(info, pixels=pixels(dest))
        except (KeyboardInterrupt, RuntimeError) as error:
            if interrupt is None or type(error) is not interrupt:
                raise
            check(not dest.exists(), "partial file")
            events.append(name)
        finally:
            for obj, key, value in reversed(undo):
                setattr(obj, key, value)
            layer.update()
            actual = snapshot(scene)
            check(actual == base, [k for k in base if actual[k] != base[k]])

    switch = (scene, "camera", other)
    run("cancel", switch, (sun.data, "energy", 3), interrupt=KeyboardInterrupt)
    run("failure", (layer, "world_override", override), (r, "resolution_percentage", 25), interrupt=RuntimeError)
    run("before")
    run("perspective", switch)
    run("lens", switch, (other.data, "lens", 40))
    run("shift", (cam.data, "shift_x", .1))
    run("clip", (cam.data, "clip_end", 4))
    run("energy", (sun.data, "energy", 2.4))
    run("angle", (sun.rotation_euler, "y", pi/3))
    run("tint", (sun.data, "color", (1, .25, .125)))
    run("hidden", (sun, "hide_render", True))
    run("world", (bg.inputs["Strength"], "default_value", 1))
    run("layer", (layer, "world_override", override))
    run("exposure", (scene.view_settings, "exposure", 1))
    run("world_energy", (bg.inputs["Strength"], "default_value", 1), (sun.data, "energy", 2.4))
    run("world_exposure", (bg.inputs["Strength"], "default_value", 1), (scene.view_settings, "exposure", 1))
    run("half", (r, "resolution_percentage", 50))
    run("after")
    check(success(bt.lights(**ctrl)) == control, "shared control")
    check(snapshot(scene) == base, "baseline")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(), baseline=base,
                empty=empty, color_override=color_override, linked=linked, markers=markers, relative=relative, control=control,
                events=events, cases=cases, restored=True)


if __name__ == "__main__":
    import bpy
    import bmesh
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    import blender_materials as bm
    from blender_phase_one import check, destination, digest, failure, success
    bm.bpy = bpy
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Render")
    bpy.context.window.scene = scene
    try:
        result = probe(root, scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(result, stream, allow_nan=False)
