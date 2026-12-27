"""独立工厂窗口。主循环重绘后分别读视口帧缓冲及 CPU Cycles 静帧。"""

import json
import os
from pathlib import Path
import struct
import sys
from time import monotonic
import traceback
from unittest.mock import patch
import zlib


def encode(width, height, pixels):
    def chunk(kind, raw):
        return struct.pack(">I", len(raw))+kind+raw+struct.pack(">I", zlib.crc32(kind+raw))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = b"".join(b"\0"+pixels[i*width*3:(i+1)*width*3] for i in reversed(range(height)))
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", header)+chunk(b"IDAT", zlib.compress(rows))+chunk(b"IEND", b"")


def scenario(root, window, area, state, report):
    ctx = bpy.context
    original = window.scene
    space = area.spaces.active
    scene = bpy.data.scenes.new("BT_Viewport")
    window.scene = scene
    a, b, sun, _, _, _ = fixture.setup(scene)
    for obj in scene.objects:
        if obj.type == "MESH":
            shader = bm.single(obj.data.materials[0].node_tree, "BSDF_DIFFUSE")
            obj.color = shader.inputs["Color"].default_value
    space.overlay.show_overlays = space.show_gizmo = False
    space.shading.light = "FLAT"
    space.shading.color_type = "OBJECT"
    scene.render.filepath = "//viewport.png"
    for name, frame, cam in (("first", 3, a), ("second", 5, b), ("third", 7, a)):
        scene.timeline_markers.new(name, frame=frame).camera = cam
    scene.frame_set(2)
    ctx.view_layer.update()
    yield
    check(ctx.scene == scene and space.camera == scene.camera == a, "initial marker sync")
    info = success(bt.viewports())
    check(info["total"] == 1 and info["active_object"]["uid"] == sun.session_uid, "factory window")
    view_id = info["items"][0]["view_id"]
    before = fixture.snapshot(scene)
    report.update(before=before, cases={}, errors={})
    view = space.region_3d

    def current():
        data = success(bt.viewports())
        check(data["items"][0]["view_id"] == view_id, "view changed")
        return data

    def plan(**opts):
        prior = current()
        data = success(bt.plan_viewport(view_id=view_id, **opts))
        check(current() == prior, "preflight changed view")
        return json.loads(json.dumps(data, allow_nan=False))

    def reject(label, result, code):
        failure(result, code)
        report["errors"][label] = result["error"]

    def shoot(name):
        yield
        state["request"] = name
        while state.get("request"):
            yield
        data = current()
        check(data["prediction"]["camera"]["uid"] == scene.camera.session_uid, name)
        dest = root/(name+".png")
        old = scene.render.filepath
        try:
            scene.render.filepath = str(dest)
            check(not dest.exists() and not dest.is_symlink() and not scene.compositing_node_group
                  and not scene.render.use_compositing and not scene.render.use_sequencer, "output")
            check(bpy.ops.render.render.poll() and bpy.ops.render.render(write_still=True) == {"FINISHED"}, name)
            case = dict(view=data, pixels=fixture.pixels(dest), size=state["size"])
            report["cases"][name] = case
            other = next(a for a in window.screen.areas if a.type == "PROPERTIES")
            for key, active, flag in (("off", area, False), ("on", area, True), ("outside", other, False)):
                path = root/(name+"_"+key+".png")
                scene.render.filepath = str(path)
                check(not path.exists() and not path.is_symlink(), "occupied")
                with ctx.temp_override(window=window, area=active):
                    op = bpy.ops.render.render
                    check(op.poll() and op(write_still=True, use_viewport=flag) == {"FINISHED"}, key)
                case[key] = fixture.pixels(path)
        finally:
            scene.render.filepath = old
        check(data == current(), "render altered view "+name)

    future = success(bt.viewports(frame=5, offset=1))
    check(future["prediction"]["camera"]["uid"] == b.session_uid and future["items"] == []
          and current() == info and fixture.snapshot(scene) == before, "marker forecast")
    report["forecast"] = future["prediction"]
    local = dict(mode="LOCAL", camera_uid=b.session_uid, zoom=10)
    p = plan(**local)
    check(p["local_render_override"] and p["viewport_render_uid"] == b.session_uid, "local override")
    reject("tamper", bt.apply_viewport(plan=dict(p, frame=8)), "STALE_PLAN")
    reject("wrong", bt.plan_viewport(view_id=view_id, mode="LOCAL", camera_uid=sun.session_uid), "NO_VIEW_CAMERA")
    reject("identity", bt.plan_viewport(view_id="missing", mode="SCENE"), "NO_VIEWPORT")
    space.lock_camera = True
    reject("lock", bt.apply_viewport(plan=p), "UNSAFE_VIEW")
    space.lock_camera = False
    space.lens += 1
    reject("stale", bt.apply_viewport(plan=p), "STALE_PLAN")
    space.lens -= 1
    verify = edit._verify

    def cancel(plan, key):
        if key == "after":
            raise KeyboardInterrupt()
        return verify(plan, key)

    with patch.object(edit, "_verify", cancel):
        reject("cancel", bt.apply_viewport(plan=p), "CANCELLED")
    check(current() == info and report["errors"]["cancel"]["details"]["restored"], "cancel rollback")
    yield from shoot("before")
    for name, opts in (("ortho", dict(mode="ORTHO", lens=70, distance=9, location=[.3, 0, 0])),
                       ("persp", dict(mode="PERSP", lens=64, distance=7)),
                       ("scene", dict(mode="SCENE", zoom=10)),
                       ("local", local),
                       ("zoom", dict(local, zoom=24)),
                       ("offset", dict(local, offset=[.10, -.05]))):
        token = success(bt.apply_viewport(plan=plan(**opts)))["recovery"]
        yield from shoot(name)
        check(fixture.snapshot(scene) == before, "scene changed "+name)
        if name == "scene":
            scene.frame_set(5)
            yield from shoot("tracked")
            scene.frame_set(2)
            yield
        if name == "local":
            reject("busy", bt.apply_viewport(plan=plan(mode="SCENE")), "BUSY")
            view.view_camera_zoom = 17
            reject("external", bt.restore_viewport(token=token), "RESTORE_CONFLICT")
            check(view.view_camera_zoom == 17, "external zoom lost")
            view.view_camera_zoom = 10
            scene.frame_set(5)
            yield from shoot("marker")
            check(scene.camera == b and space.use_local_camera and space.camera == b, "local binding")
            reject("frame", bt.restore_viewport(token=token), "RESTORE_CONFLICT")
            scene.frame_set(7)
            yield from shoot("back")
            scene.frame_set(2)
            yield
        success(bt.restore_viewport(token=token))
        reject("used_"+name, bt.restore_viewport(token=token), "UNKNOWN_RECOVERY")
        yield
        check(current() == info and fixture.snapshot(scene) == before, "return "+name)
    space.use_local_camera = True
    space.camera = b
    yield from shoot("bound")
    follow = plan(mode="SCENE", zoom=10)
    check(not follow["local_render_override"] and follow["viewport_render_uid"] == a.session_uid, "scene plan")
    token = success(bt.apply_viewport(plan=follow))["recovery"]
    yield from shoot("follow")
    success(bt.restore_viewport(token=token))
    yield
    check(space.use_local_camera and space.camera == b and current() == report["cases"]["bound"]["view"],
          "original local binding lost")
    space.use_local_camera = False
    yield from shoot("after")
    check(current() == info and fixture.snapshot(scene) == before and not edit._pending, "baseline")
    window.scene = original
    yield
    check(ctx.scene == original and not bpy.data.filepath, "original scene")


def main():
    root = Path(sys.argv[-1]).resolve(strict=True)
    flags = sys.argv[1:sys.argv.index("--")]
    check(not bpy.app.background and not bpy.data.filepath and not bpy.data.is_dirty
          and {"--factory-startup", "--disable-autoexec", "--offline-mode", "--no-window-focus"} <= set(flags)
          and Path(flags[flags.index("--python")+1]).samefile(__file__) and not any(root.iterdir())
          and Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"prefs", "isolated window")
    ctx = bpy.context
    ctx.preferences.view.show_splash = False
    ctx.preferences.view.use_save_prompt = False
    window, = ctx.window_manager.windows
    area, = [a for a in window.screen.areas if a.type == "VIEW_3D"]
    report = dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string)
    state = {}
    deadline = monotonic()+120
    steps = scenario(root, window, area, state, report)

    def draw():
        name = state.get("request")
        if not name or ctx.area != area or ctx.window != window:
            return
        try:
            import gpu
            fb = gpu.state.active_framebuffer_get()
            x, y, w, h = fb.viewport_get()
            check((w, h) == (ctx.region.width, ctx.region.height), "region mismatch")
            raw = fb.read_color(x, y, w, h, 3, 0, "UBYTE")
            raw.dimensions = w*h*3
            pixels = bytes(raw)
            state["size"] = [w, h]
            with (root/(name+"_view.png")).open("xb") as stream:
                stream.write(encode(w, h, pixels))
        except Exception:
            state["failure"] = traceback.format_exc()
        state["request"] = None

    handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), "WINDOW", "POST_PIXEL")

    def tick():
        try:
            check(monotonic() < deadline and "failure" not in state, str(state))
            with ctx.temp_override(window=window, area=area):
                next(steps)
                area.tag_redraw()
            return .18
        except StopIteration:
            report["restored"] = True
        except Exception:
            report["error"] = traceback.format_exc()
            print(report["error"], flush=True)
        bpy.types.SpaceView3D.draw_handler_remove(handle, "WINDOW")
        with (root/"receipt.json").open("x", encoding="utf8") as stream:
            json.dump(report, stream, allow_nan=False)
        if (not bpy.data.filepath and len(ctx.window_manager.windows) == 1 and
                Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"prefs"
                and bpy.ops.wm.quit_blender.poll()):
            bpy.ops.wm.quit_blender()

    bpy.app.timers.register(tick, first_interval=1.5)


if __name__ == "__main__":
    import bpy
    import bmesh
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _viewport_edit as edit
    import blender_render as fixture
    import blender_materials as bm
    from blender_phase_one import check, digest, failure, success
    fixture.bpy = bm.bpy = bpy
    fixture.bmesh, fixture.bm, fixture.digest, fixture.check = bmesh, bm, digest, check
    main()
